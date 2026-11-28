# Round 8 spec — the M1 stale-tile argument loss: witnesses re-verified at HEAD, and the exact patch

**Date:** 2026-11-17 · **Task:** t63 (read-only spec; the implementation is a later wave) ·
**Source under test:** `e07cfcd`, the working tree's HEAD, unmodified — every lift ran against a
private `git archive HEAD` copy in `%TEMP%`, never the shared tree (two members were live in it) ·
**No build, no Limbus export:** every number below is an in-process lift ·
**Fixtures:** `limbus-live` (metadata `e1d6b4fe…`, binary `1ecca01a…` — the fixture round 7's
audit used) and the archived `limbus` (`e17855a5…` / `e6312d92…`), because
`tests/game_baselines.py` has no `limbus-live` row and committed tests must use the archived build ·
**Parent item:** `docs/round7-backlog.md` §7 item 4 · **Prior work:**
`docs/audit-binder-argloss-r7.md` (its placement correction holds; three of its details are revised
in §0) · **Artifacts:** scratch only, `%TEMP%/t63/`, §7.

**Answer in one paragraph.** Both witnesses reproduce exactly at HEAD: the guard renders
`ThrowNullReferenceException(s_40)` in the dry pass and `ThrowNullReferenceException(0)` in the
real pass, and the gate experiment still attributes the zero to **M1** (stale-tile forwarding) and
to nothing else (`narrow_null_edge` OFF changes nothing). The patch is thin and pinnable — a
record-only "address escape" in `_kill_byref_slots` plus one covering-read guard at the top of
`_stack_piece` (§2) — and on a bounded corpus it changes **exactly one method**, mi 19, clearing
its zero. But mi 19 is a **composite** witness: its stale tile has a *second* consumer (a
`Dictionary.TryGetValue` **key**), and restoring the value there turns that call into the exact
`bool f = d.TryGetValue(k, out x); if (!(d.TryGetValue(k, out x)))` shape fix 199 reverted (§2.6).
mi 57 is clean: **3 changed lines, nothing else in the body**. So the landing decision in §2.7 is:
accept mi 57 as the witness and record mi 19's duplicate as a separate, named defect — or hold
until that duplicate is fixed. What must not happen is landing with mi 19 asserted clean.

---

## 0. Method, and the three details of the round-7 audit this document revises

Instrument: load the fixture once in-process, lift with `Decompiler(Lifter(il))`, and observe the
real seam (`Lifter._read_mem`, `_aggregate_load`/`_stack_piece`, `_kill_byref_slots`,
`Lifter.emit`) through pure wrappers. A candidate patch is installed as wrapper *behaviour* — no
file is edited — and every A/B is a **real diff of the emitted bodies** (scratch `%TEMP%/t63`,
§7), not a line count: an index-wise comparison over-reports wildly (a one-line insertion reports
~55 "changed" lines), which is how this session's first pass mis-sized the blast radius.

| round-7 audit | HEAD measurement |
|---|---|
| `_kill_byref_slots` is `calls.py:2622` | it is **`calls.py:3000`** now (the byref walk is 3039-3075); `_stack_piece` (`aggregates.py:392`) and `_read_mem_raw` (`insn.py:2083`) did not move |
| the decline path prints `s_40`, "byte-identical to what the dry pass prints" | true of the **read**; the *emitted* real-pass line is `_bind`-renamed to the slot temp (`obj1` at both witnesses): `ThrowNullReferenceException(obj1)`, null test `((byte*)obj1 + 0x10)[0] == null` |
| record the escape "for **every** byref/`out` argument position … regardless of whether the width resolves" | narrow it to the **`size is None`** branch (§3.4): recording at provable-width slots is measured to cost 4 lines at mi 19 and buys nothing, because fix 199's `_stack_store(off, size, None)` is already the precise authority there |

Reproducibility: the BASE body was lifted twice inside one process and once in each of two other
processes, and the recommended body was produced by three different prototype shapes (read-decline,
tile-drop, and a faithful re-implementation of the walk's own short-circuits) — all byte-identical
(§7 hash table). `PYTHONHASHSEED=0` throughout.

---

## 1. The witness, re-verified at HEAD

### 1.1 Identity and the dry/real pair (the audit's proof shape, reproduced)

| mi | owner.method | VA (`limbus-live`) | VA (`limbus`) | guard calls | zero first argument |
|---:|---|---|---|---:|---:|
| 19 | `.DrawTransparentDepthRendererFeature.AddRenderPasses` | `0x1809112d0` | `0x1809092d0` | 1 | **1** |
| 57 | `.CustomGrabPassFeature.ShouldRenderBeforeTransparentDepth` | `0x1809158c0` | `0x18090d8c0` | 1 | **1** |

```
mi 19  .DrawTransparentDepthRendererFeature.AddRenderPasses  VA 0x1809112d0   (limbus-live)
   [dry]  0x1809118fb  UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(s_40);
   [real] 0x1809118fb  UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(0);

mi 57  .CustomGrabPassFeature.ShouldRenderBeforeTransparentDepth  VA 0x1809158c0
   [dry]  0x180915b11  UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(s_30);
   [real] 0x180915b11  UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(0);
```

The archived build prints the same two pairs at `0x1809098fb` / `0x18090db11`. The divergent
*memory read* is one instruction earlier in both, and its derived field read follows it:

```
mi 19  disp=0x40  dry=('s_40','obj')            real=('0','bits')            # mov rdi,[rsp+40h]
       disp=0x10  dry=('*(s_40 + 0x10)','ptr')  real=('*(0 + 0x10)','ptr')   # the guard's null test
mi 57  disp=0x30  dry=('s_30','obj')            real=('0','bits')
       disp=0x10  dry=('*(s_30 + 0x10)','ptr')  real=('*(0 + 0x10)','ptr')
```

### 1.2 The declined invalidation, and the *contrast* that proves the walk is right

`_kill_byref_slots` calls at HEAD, real pass, with the argument list it is handed:

```
mi 19  0x180911469  UnityEngine.GameObject.TryGetComponent
       args = ['t1001.camera.gameObject', '&s_40', '*(*(t1003 + 0x38) + 0x8)', 'v71']
       _stack_offset = [None, -40, None, None]      dropped = (none: DECLINED)   <-- the defect
mi 19  0x180911670  System.Collections.Generic.Dictionary`2.TryGetValue
       args = ['t1004', '*(0 + 0x20)', '&s_80']
       _stack_offset = [None, None, 24]             dropped = ['!mem:24:8']     <-- fix 199 works
mi 57  0x180915a71  UnityEngine.GameObject.TryGetComponent
       args = ['t1001.camera.gameObject', '&s_30', '*(*(t1004 + 0x38) + 0x8)', 'v78']
       _stack_offset = [None, 8, None, None]        dropped = (none: DECLINED)
```

Four facts, each needed by the patch:

* **One coordinate space.** `_stack_offset` is the *absolute* frame address
  (`rsp_delta + sdisp(disp)`): −40 (`-0x28`) for `[rsp+0x40]` in mi 19's frame, 8 for mi 57's
  `[rsp+0x30]`. `_stack_address` (`aggregates.py:31-39`) computes exactly that number,
  `_stack_store` keys `!mem:<that>:n` on it, and `_kill_byref_slots` already passes it to
  `_stack_store` — proved by the `!mem:24:8` drop *in the same method*. The escape needs no
  conversion, and the slot *name* (`s_40`, `s_30`) is a different key space (disp, via `slot_var`).
* **Only the width gate is missing.** The walk, the slot resolution, `stack_values.pop` and
  `_kill_stale` all run at both witnesses; only `if size is not None:` (`calls.py:3072`) declines,
  because the pointee is the open `T` of `TryGetComponent<T>` and `_sf_field_size_closed` returns
  `None`.
* **Contrast inside one method.** The same method's `TryGetValue` site has a *provable* width 8 and
  drops its tile — so the walk and the coordinate space are correct and only the unprovable-width
  branch is inert. That contrast is the positive control for this spec.
* **The second stale consumer.** Note `*(0 + 0x20)` as the `TryGetValue` **key**: the key is the
  stale zero plus 0x20, i.e. the same tile consumed by a second instruction. See §2.6.

### 1.3 The gate experiment (M1 vs M2), re-run at HEAD

Both gates are pure observers installed before the lift: `narrow_off` suppresses
`narrow_null_edge`'s zero write at the `_RegState.__setitem__` boundary by caller-frame name;
`tile_off` makes `_stack_piece` return `None` unconditionally.

| mi | guard calls | zero (HEAD) | `narrow_null_edge` OFF | `_stack_piece` OFF | attribution |
|---:|---:|---:|---:|---:|---|
| 19 | 1 | 1 | 1 (body unchanged) | **0** (body changed) | M1 |
| 57 | 1 | 1 | 1 (body unchanged) | **0** (body changed) | M1 |

M2 (`dec/analyze.py:76-107`) still contributes **none** of the sampled zeros, exactly as the audit
found; it stays in the test list only as something the fix must not re-enable.

---

## 2. The patch, exactly

Invariant to establish: **a stack tile may be used as a read authority only while no call has been
given that slot's address.** Today `_kill_byref_slots` enforces it only where the pointee width is
provable, and nothing else enforces it at all: `_stack_piece` forwards any tile carrying `_slice`
provenance.

Two hunks plus two small accessors. The patch **records** an escape; it never emits a store, never
fabricates a width, and never touches `_stack_store`.

### 2.1 Hunk A — `il2cpp/lifter/calls.py::_kill_byref_slots` (line 3000; walk 3039-3075)

Move the pointee/size resolution **above** the slot-name resolution (both are pure; no behavioural
change), and record the escape in the `size is None` branch — the branch where the store declines
today. Recording there, after the `if name is None: continue`, keeps the walk's own short-circuits
intact (`break` on an unreadable param row, `continue` on an unresolved slot).

```python
            off = getattr(e, '_stack_offset', None)
            if off is None:
                continue
            pointee = (pt[0], pt[1] & ~(1 << 29))
            # the closed-instantiation resolver falls back to the plain
            # span authority, so a host without it keeps the pre-fix path.
            closed = getattr(self.il, '_sf_field_size_closed', None)
            if closed is not None:
                size = closed(pointee, 0, subst)
            else:
                size = self.il._sf_field_size(pointee, 0)
            name = e.text[1:] if e.text.startswith('&') and _REFARG_RX.fullmatch(e.text[1:]) else None
            if name is None:
                for addr, nm in self.stack_map.items():
                    if addr == off:
                        name = nm
                        break
            if name is None:
                continue
            if size is None:
                # NO width proof. Do NOT invent one (the docstring's reverted
                # blanket fallback). RECORD that a call received this slot's
                # ADDRESS, so `_stack_piece` will not answer a read that covers
                # it. Record only: nothing is emitted and no tile is dropped.
                self._slot_escapes().add(off)
            else:
                self._stack_store(off, size, None)
            self.stack_values.pop(name, None)
            self._kill_stale(name)
```

Every existing effect is byte-identical: same `_stack_store(off, size, None)` where the width
resolves, same `stack_values.pop`, same `_kill_stale`, same trust gate (`_type_enum(rty) != 0x15`),
same sret slot arithmetic, same `_sf_field_size_closed` → `_sf_field_size` fallback for hosts
without it. Everything fix 199's docstring protects stays protected.

### 2.2 Hunk B — `il2cpp/lifter/aggregates.py::_stack_piece` (line 392)

One guard as the function's first statement, before both tile loops:

```python
    def _stack_piece(self, start, width, expected=None, allow_gaps=False):
        if self._slot_escaped(start, width):
            # a call received this slot's address, so no cached tile over it is
            # an authority any more. None is the EXISTING decline path: the read
            # falls through to `_read_mem_raw`'s stack-home branch and names the
            # slot honestly.
            return None
```

**The predicate.** `start` is the read's first byte (`_stack_address`, `aggregates.py:31`), `width`
the instruction's real memory width (`MemorySizeExt.size`, never a defaulted 8); escapes are
absolute frame addresses:

```python
    def _slot_escaped(self, start, width):
        for e in self._slot_escapes():
            if start <= e < start + width:      # the read covers the escaped address
                return True
        return False
```

* Condition: **the read covers the escaped address** (`start <= E < start + width`). A read
  entirely *below* `E` (`start + width <= E`) is provably untouched by a write that starts at `E`,
  and keeps today's tile — that minimality is what makes the diff small.
* Rejected symmetric test (`start + width > E`, measured as `V2/reach`): it declines every read at
  any address *above* an escaped slot. At mi 19 it also declined the `TryGetValue` out-slot reads
  at 24/32/16/8 — slots the callee never received (§3.3). It is a superset of the address space,
  not of the hazard.
* Residual, stated honestly: a callee writing *past* its own slot start (a wide `out T` struct)
  could still make a neighbouring slot's tile stale. Proving that needs the pointee width — the
  unprovable fact itself — so the predicate stays at the provable overlap and the bounded pins
  (§4.6, measured: exactly one changed method on two builds) are the evidence that no such site is
  in the sample. Do not widen it "for safety": that is the `reach` mistake with extra steps.

### 2.3 The escape state and its lifetime

```python
    def _slot_escapes(self):
        # per (method, analyze pass). `regs` is replaced wholesale per pass
        # (analyze.fresh_regs) and one Lifter/Decompiler serves every method of
        # a build (tools/validate_corpus.py:214), while ~80 tests build a
        # Lifter with `__new__` and never run `__init__` -- so the map is
        # created lazily and KEYED, never reset by hand.
        key = (getattr(self, '_current_method', None), bool(getattr(self, 'dry', False)))
        st = self.__dict__.get('_slot_esc')
        if st is None or st[0] != key:
            st = (key, set())
            self.__dict__['_slot_esc'] = st
        return st[1]
```

* `_current_method` is set per pass by `_setup_entry` (`state.py:2016`), `dry` per block by
  `exec_block` (`analyze.py:118`). Both accesses are `getattr`-defensive because the test doubles
  have neither.
* Why keyed rather than a plain set: a never-reset set would (i) carry the **dry** pass's escapes
  into the **real** pass and there decline reads that *precede* the escape in execution order —
  changing output at sites that are correct today — and (ii) leak into the next method. The dry and
  real passes walk the same CFG in the same order, so a keyed set records at the same points in
  both.
* Placement: both accessors live beside `_stack_piece` in `aggregates.py` (the reader and the
  predicate in one file); `calls.py` only calls `_slot_escapes()`.
* No `__init__` edit, no `dec/analyze.py` edit, no emitter edit.

### 2.4 The decline path — confirmed, with the correction of §0

`_stack_piece → None` ⇒ `_aggregate_load` returns `None` (`aggregates.py:611-646`) ⇒
`_read_mem_raw` (`insn.py:2083-2087`) falls through to the stack-home branch
(`insn.py:2197-2223`), which returns `Expr(slot_var(disp), slot_types.get(var), kind)`.

Measured at both witnesses: the **dry** pass renders the literal slot name (`s_40` / `s_30`), and
the **real** pass renders the same expression after `_bind` renames its second use (`obj1`). So the
emitted guard becomes, for mi 57:

```
if (((byte*)obj1 + 0x10)[0] == null)            // bytes 0x10.. of the slot = m_CachedPtr
{
    UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(obj1);
}
else
{
    return UnityEngine.Behaviour.get_isActiveAndEnabled_Injected(((byte*)obj1 + 0x10)[0]);
}
```

"byte-identical to today's dry text" therefore holds for the read, not for the emitted line.

### 2.5 What the patch must not change

* `_kill_byref_slots`: the provable-width store, `stack_values.pop`, `_kill_stale`, the sret slot
  arithmetic, the byref-return trust gate, the `_sf_field_size_closed` fallback.
* `_stack_piece`: both tile loops, `allow_gaps`, `_parts`, `_piece_value`/`_fragment` provenance.
* Any site whose slot address never escapes: the escape set is empty, so `_stack_piece` is
  byte-identical. Measured: `limbus-live` methods [0,12) — 7 liftable bodies, **0 changed**.
* Blast radius to be aware of (all decline-by-default): `_stack_piece` is also the choke point for
  `_stack_struct` (`aggregates.py:446,460,476`) and for stack-argument recovery
  (`calls.py:2796`), so an escaped home also declines whole-struct reloads and stack-argument tiles
  *from that home*. No such site fired in the bounded pins.

### 2.6 The measured residual — mi 19 is a **composite** site

With the recommended patch installed, mi 19 renders the honest guard (good) and the same method's
`TryGetValue` becomes the forbidden duplicate (bad). The whole diff, both directions:

```diff
@@ if (!(universalCameraData1.camera.gameObject.TryGetComponent<object>(out obj1)))
-if (((byte*)16)[0] == null)                            # 16 == 0 + 0x10
+if (((byte*)obj1 + 0x10)[0] == null)
 {
-    UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(0);
+    UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(obj1);
 }
@@ else
     UnityEngine.Rendering.Universal.RenderObjectsPass renderObjectsPass3;
-    if (!(UnityEngine.Behaviour.get_isActiveAndEnabled_Injected(((byte*)16)[0])))
+    if (!(UnityEngine.Behaviour.get_isActiveAndEnabled_Injected(((byte*)obj1 + 0x10)[0])))
@@ else
+    int num1 = ((int*)((byte*)obj1 + 0x20))[0];
     System.Collections.Generic.Dictionary<int, …RenderObjectsPass> dictionary1 = this.sourceMaterialPasses;
     UnityEngine.Rendering.Universal.RenderObjectsPass renderObjectsPass1 = default;
-    if (!(dictionary1.TryGetValue(((byte*)32)[0], out renderObjectsPass1)))      # 32 == 0 + 0x20
+    bool flag8 = dictionary1.TryGetValue(((int*)((byte*)obj1 + 0x20))[0], out renderObjectsPass1);
+    if (!(dictionary1.TryGetValue(num1, out renderObjectsPass1)))
     {
-        int num1;
@@ else
         UnityEngine.Rendering.Universal.RenderObjectsPass renderObjectsPass2 = new …(…, num1, customCameraSettings1);
-        num1 = ((byte*)32)[0];
         System.Collections.Generic.Dictionary<…> dictionary2 = this.sourceMaterialPasses;
@@ else
         renderObjectsPass3 = renderObjectsPass2;
-        bool flag9 = dictionary2.TryInsert(((byte*)32)[0], renderObjectsPass2, InsertionBehavior.ThrowOnExisting);
+        bool flag9 = dictionary2.TryInsert(num1, renderObjectsPass2, InsertionBehavior.ThrowOnExisting);
     }
```

What this establishes, measured rather than argued:

* **The duplicate is a property of the restoration, not of the patch shape.** All four shapes that
  restore the value produce it: read-decline with the escape recorded for every byref argument,
  read-decline with it recorded only where the width is unprovable, the faithful walk replication,
  and the tile-drop variant. `TryGetValue` count in the body: BASE 1, every patched shape 2.
* **Mechanism, as far as measured.** The honest read makes the dictionary **key** a bindable
  expression, so `_note_use` (`state.py:2205-2223`) materializes it (`int num1 = …`); the call's
  argument text differs between two renderings and `_bind` (`state.py:2265`) materializes the call
  itself (`bool flag8 = …`) while the condition keeps the full text. That seam is
  `calls.py`/`state.py`, **not** `aggregates.py`, and it is the pre-existing latent defect exposed
  here. It is not root-caused to one line in this spec, and it is out of scope for item 4.
* **The `_no_bind` shortcut is refuted.** Marking the honest slot read `_no_bind` (to keep the key
  cheap, the shape BASE has) is byte-identical to the plain patch at both witnesses (§7 hashes), so
  chaining the key's binding is not the lever. Do not spend a wave on it.
* **Today's text at that site is not correct either:** `((byte*)32)[0]` is a dereference of address
  32 in emitted C#. The choice is "wrong value, no duplicate" (today) versus "right value,
  duplicated lookup" (patched) at this one method.

### 2.7 The landing decision (DECIDED: Option A, with three conditions)

**DECIDED by the captain, 2026-11-17: OPTION A.** The reasoning recorded with it: "wrong value, no
duplicate" versus "right value, duplicated lookup" is a choice between two wrong outputs, and
today's is the one that prints a dereference of literal address 32 — so landing the honest value
and *naming* the duplicate is more honest than keeping a fabricated address to avoid admitting a
second bug. The three conditions are part of the landing contract, not advice:

1. **Acceptance witness is mi 57**: 3 changed lines, zero cleared, no duplicate, no unrelated
   churn; its before/after goes into the task record with the body hashes already measured
   (BASE `290022c330c2` → `aa70392e7b38`), quoted here so it can be pasted:

   ```diff
   @@ mi 57 .CustomGrabPassFeature.ShouldRenderBeforeTransparentDepth  VA 0x1809158c0
    if (!(universalCameraData1.camera.gameObject.TryGetComponent<object>(out obj1)))
    {
        return false;
    }
   -if (((byte*)16)[0] == null)
   +if (((byte*)obj1 + 0x10)[0] == null)
    {
   -    UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(0);
   +    UnityEngine.Bindings.ThrowHelper.ThrowNullReferenceException(obj1);
    }
    else
    {
   -    return UnityEngine.Behaviour.get_isActiveAndEnabled_Injected(((byte*)16)[0]);
   +    return UnityEngine.Behaviour.get_isActiveAndEnabled_Injected(((byte*)obj1 + 0x10)[0]);
    }
   ```

2. **mi 19 is pinned AS A COMPOSITE, with its current text asserted exactly** — not an `xfail`, not
   a comment, not silence. The test names the duplicate (`bool flag8 = dictionary1.TryGetValue(…)`
   followed by the re-render in the `if`) and asserts **both** the restored guard
   (`ThrowNullReferenceException(obj1)`, `((byte*)obj1 + 0x10)`) **and** the duplicate's presence.
   Its docstring must say the duplicate is a SEPARATE `_bind`/`_call` materialization defect
   (`state.py:2205-2223` materializing the key, `state.py:2265` materializing the call) and that
   the pin exists so the duplicate cannot spread silently. Documenting is not forgiving.
3. **`_no_bind` stays refuted and unspent** (§2.6: byte-identical body), and **§3.1's pointer-sized
   fallback stays forbidden** with `tests/test_fix199_byref_pipeline.py`'s pin untouched.

Landing mechanics: `calls.py` (Hunk A) is sequenced by the captain behind the t61 commit, because
two live edits must not share one file — so implementation waits for that confirmation.

**Named round-9 item (recorded with this decision).** The `_bind`/`_call` materialization seam
behind the mi-19 duplicate — `_note_use` materializing a bindable key expression, then the call's
argument text differing between two renderings so `_bind` materializes the call itself — is a named
round-9 item with both witnesses (§1) and four refuted restoration shapes (§2.6). The rejected
alternatives were **not** an argument against landing: Option A lands the stale-tile fix and this
item owns the duplicate.

---

## 3. What must not be tried (each with the measurement that forbids it)

### 3.1 A blanket pointer-sized width fallback — reverted in fix 199, pinned

Do not synthesize a width to make the store fire (`_sf_field_size(pointee, 0) or 8` and friends).
The reverted experiment is recorded in `_kill_byref_slots`' docstring (`calls.py:3017-3023`) and
pinned as a falsifiable test:
`tests/test_fix199_byref_pipeline.py::test_unknown_pointee_width_declines_the_store` (line 247)
asserts `stack_store_calls == []`, and the shape that must never reappear is

```
bool f = d.TryGetValue(k, out x); if (!(d.TryGetValue(k, out x)))
```

That pin must stay green, byte-for-byte, with the escape patch installed (§4.3) — note it would
also *not* have fixed mi 19 (§2.6), which is a second reason the slope is a dead end.

### 3.2 Dropping the tile at the escaped address instead of declining the read ("V5")

Measured at mi 19: it clears the guard zero and produces the **same** duplicate and the same
`int num1 = …` materialization — its body is **byte-identical** to the recommended one
(`8a56dd9eca85`, §7). So it buys nothing while adding a mutation of `regs`, and it is the fallback
family fix 199 already rejected: it removes a fact where the escape only needs to refuse a read.

### 3.3 The symmetric "reaches or passes" predicate (`start + width > E`) — "V2/reach"

Measured: at mi 19 the reach test makes **14** declines where the covering test makes **8** — the
extra six at addresses 24/32/16/8, none of which any call received (24 is the `TryGetValue` out
home, whose tile fix 199 had already dropped at the correct width). The two predicates produce the
**same body** at both witnesses (mi 19 with escapes recorded everywhere: `269341fb7245` both), so
the reach test buys nothing and can only cost sites on a wider corpus — every read above an escaped
home is a site it silently degrades. Use the covering test (§2.2).

### 3.4 Recording the escape for **provable**-width arguments — the audit's literal wording

Measured: recording at provable-width slots also records the `TryGetValue` out home (24), and that
changes mi 19's body by 4 lines — the `renderObjectsPass3` declaration, its assignment, and the two
statements that then read `renderObjectsPass1` instead (body `269341fb7245` versus the recommended
`8a56dd9eca85`). Fix 199's `_stack_store(off, size, None)` is already the precise authority there,
so this buys nothing. mi 57 is identical under both (`aa70392e7b38`), so the narrowing is free.
Record only in the `size is None` branch.

### 3.5 Two shortcuts that look tempting and are wrong

* **Do not carry the escape as a `!esc:` fact in `regs`.** `!mem:` keys are merged with a
  unanimous-tile proof (`analyze.py:696-716, 872-882`) that assumes `Expr` values; an escape is not
  a value and would need the merge machinery taught a new type. The keyed set is the cheap,
  auditable form of the same scoping.
* **Do not clear the escape on a later store.** A store to the slot does re-establish authority,
  so this is a tempting refinement — but at mi 19 the `renderObjectsPass1 = default` store
  *precedes* the `TryGetValue` call, so clearing would not remove the duplicate; and it is a second
  unmeasured state transition. If a future pin shows the extra declines cost real sites, measure
  that refinement with a gate, not by argument.

---

## 4. Tests the implementation must satisfy

Portable tests need no game. Game tests use `@pytest.mark.game('limbus')` with
`baseline_game_decompiler` — the **archived** build in `tests/game_baselines.py`, never
`limbus-live`. mi/VA for both builds are in §1.

**4.1 Witness test (fails today, passes after).** Lift mi 57 and mi 19 in-process; assert no line
contains `ThrowNullReferenceException(0)`, and assert the guard's argument names the value its null
test derives from (`obj1` against `((byte*)obj1 + 0x10)[0]`). Measured: `zero=1` at both today,
`zero=0` at both after. Committed form: the class assertion over a bounded prefix (§4.6) plus the
two exact bodies (BASE hashes in §7 — assert the *patched* hashes only after the body is reviewed).

**4.2 The M1/M2 gate pair (the discriminator).** With `_stack_piece` neutralised (returns `None`)
both witnesses must render a non-zero argument; with `narrow_null_edge`'s zero write suppressed they
must still render `0`. Measured at HEAD: `tile_off → 0 zeros` (body changed), `narrow_off → 1 zero`
(body unchanged, §1.3). Pin the pair: it is what distinguishes M1 from M2, and a future M2
regression would move the second column.

**4.3 The fix-199 no-duplicate check.** `tests/test_fix199_byref_pipeline.py` stays fully green and
unchanged, and gains one assertion: at the unprovable-width site the escape is **recorded** while
`stack_store_calls` stays `[]` (record-only is the point). At the body level, assert that no method
in the bounded pin contains a `= X.TryGetValue(…)` / `if (!(X.TryGetValue(…)` pair **except mi 19**,
and that mi 19's exception is itself asserted exactly — the restored guard and the duplicate's
current text — per §2.7 condition 2, with a docstring naming the separate `_bind`/`_call`
materialization defect. The exception is named in the test; it is never skipped and never `xfail`.

**4.4 New portable tests, extending `tests/test_fix199_byref_pipeline.py` (its `make_lifter` at
line 65 is the harness; `Lifter.__new__` at line 98 means no `__init__`).** These shapes were run
against the prototype and pass (scratch `%TEMP%/t63/micro.py`, 9/9):
* `test_unprovable_width_records_the_escape` — `stack_store_calls == []` **and** the escape set is
  `{0x30}` (fails if the record is dropped).
* `test_the_escape_declines_the_covering_read` — with a `!mem:48:8` tile present:
  `_stack_piece(0x30, 8) is None`, `_stack_piece(0x28, 16) is None` (reaches the escape), while
  `_stack_piece(0x20, 16)` and `_stack_piece(0x2c, 4)` still return the tile (the minimality pin).
* `test_provable_width_records_no_escape` (§3.4) and `test_a_by_value_argument_records_no_escape`.
* `test_a_new_pass_or_method_starts_with_no_escapes` — flip `dry` / `_current_method`, assert the
  set is empty (the lifetime pin).

**4.5 The M2 regression (must not be re-enabled).** Keep `tests/test_r5_unitynull.py` and
`tests/test_r5_unitynull_adversarial.py` green — in particular the `_UnityNullOperand` proof-channel
tests (`test_the_fold_marks_the_comparison_operand_with_the_proof`, line 543) that make
`narrow_null_edge` skip a *proved* fold by provenance. Add the audit's §7.3 shape: on a **non-proved**
`NAME == null` edge with `NAME` live in an argument register, the guard argument must not be
rewritten to `0`. M2 contributes 0 today; the fix must not start it contributing.

**4.6 Bounded corpus pin.** In-process, one `Decompiler` reused across methods
(`tools/validate_corpus.py:214` is the driver shape), `PYTHONHASHSEED=0`, per method: `body_sha256`,
guard-call count, zero count, duplicate count. Required: zero count 2 → 0 on the prefix; **no method
gains a zero**; **no new duplicate pair** (mi 19 per §4.3); crashes 0; every changed method listed
with its diff. Measured on this machine (≈40-120 s/method under contention; the archived build's
`[0,20)` pin took 646 s for 15 methods on the BASE arm and 836 s on the patched arm) — bound the
fast loop to 20-30 methods and run a full sweep only once the shape is settled. Do not measure a
tree another member is editing: use a private `git archive HEAD` copy.

---

## 5. The scope collision

* **`il2cpp/lifter/calls.py` is owned this wave by t61 (`inst-fixer`)** — scope
  `il2cpp/lifter/calls.py`, `il2cpp/runtime/types.py`, `tests/test_r8_object_inst.py`
  (backlog §7 item 3, the fabricated `<object>` instantiation). The hunk to add there is exactly
  §2.1: inside `_kill_byref_slots` (line 3000; the walk 3039-3075), the pointee/size block moved
  above the slot-name block plus the single `self._slot_escapes().add(off)` in the `size is None`
  branch — nothing else in that file. It must be written by the owner or after their write lands,
  and both changes share one A/B and one pin (both change call-site behaviour).
* **`il2cpp/lifter/aggregates.py` is unowned this wave**: it carries Hunk B and both accessors
  (§2.2-2.3).
* Tests: `tests/test_fix199_byref_pipeline.py` (portable), a new `tests/test_game_r8_stale_tile.py`
  for the two witnesses — coordinate the file name with whoever owns the game-test baseline row.
* Docs: this file is t63's only artifact. Update `docs/round7-backlog.md` §7 item 4 only when the
  item lands.

---

## 6. What this document does **not** establish

* No full-corpus sweep (≈3 h) and no build. The pins are bounded prefixes on two builds.
* The `_bind`/`_call` mechanism behind the mi-19 duplicate is identified by its measured trigger and
  by which seam it lives on; it is **not** root-caused to a single line and is out of scope here.
* The 4,439 zero-argument sites of the round-5 tree are **historical**, not a current count (the
  audit already said so; nothing here revives it). At HEAD the bounded population is the two
  witnesses.

---

## 7. Reproduction, and the hash table

Scratch only, `%TEMP%/t63/`. The private copy is `git archive HEAD` extracted outside the repo with
`fixtures/registry.json` copied in and its relative `game_dir` entries repointed at the real fixture
directories.

```
$env:T63_HEAD = "$env:TEMP\t63\head"      # git archive HEAD + fixtures/registry.json
$env:T63_OUT  = "$env:TEMP\t63"
$env:PYTHONHASHSEED = '0'
python probe.py --methods 100 --variants "V2/reach,V5/reach"   # §1 dumps, §1.3 gates, §3 variants
python probe_limbus.py 120                                     # the archived build: same witnesses
python final.py 30                                             # BASE/escape-variants + bounded pin
python faithful.py                                             # the faithful walk + BASE twice
python bodies2.py member ; python nobind.py 12                 # real diffs + the _no_bind negative
python micro.py                                                # the §4.4 portable shapes
```

| file | what it answers |
|---|---|
| `t63_probe.jsonl` / `.txt` | §1 baseline dumps, §1.3 gate table, §3 variant table |
| `t63_final.jsonl` / `.txt` | §2.6 duplicate counts per variant, escape/decline events, pin rows |
| `t63_limbus2.jsonl` / `.txt` | the archived build's equivalent of §1 + its pin |
| `t63_nobind.jsonl` | the `_no_bind` negative (§2.6) |
| `micro.py` | the §4.4 portable shapes (9/9 pass against the prototype) |
| `bodies/*.cs` | every body the diffs and hashes come from |

Body sha256 (`limbus-live`, first 12 hex; `BASE` is the same body in all runs):

| body | sha256 | note |
|---|---|---|
| mi 19 BASE | `12b2bdacabd8` | 132 lines, zero 1, no duplicate |
| mi 19 **recommended** (escape in the `size is None` branch) | `8a56dd9eca85` | 132 lines, zero 0, duplicate 1 |
| mi 19 tile-drop `V5` | `8a56dd9eca85` | identical body to the recommended one (§3.2) |
| mi 19 escape for every byref arg `V2` | `269341fb7245` | + the 4-line `renderObjectsPass3` move (§3.4) |
| mi 19 `_no_bind` shortcut `V2n` | `8a56dd9eca85` | refuted (§2.6) |
| mi 57 BASE | `290022c330c2` | 36 lines, zero 1 |
| mi 57 recommended / `V2` / `V5` | `aa70392e7b38` | 36 lines, zero 0, no duplicate |

Bounded pins (BASE vs the recommended patch, in-process, same driver shape as a build; every pin
ran from the private HEAD copy, never the shared tree):

| fixture | methods | liftable | changed | witness effect | crashes |
|---|---:|---:|---:|---|---:|
| `limbus` (archived) | [0,20) | 15 | **1** (mi 19) | zero 1 → 0, lines 132 → 132, dups 0 → 1 | 0 |
| `limbus-live` | [0,30) | 25 | **1** (mi 19) | zero 1 → 0, lines 132 → 132, dups 0 → 1 | 0 |
| `limbus-live` (`_no_bind` shortcut) | [0,12) | 7 | 0 | no witness in range; nothing moves | 0 |
