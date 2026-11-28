# Round 6 close-out — what landed, which numbers to trust, and the round-7 queue

**Date:** 2026-11-15 · **Commits:** `37e2ff5` … `c803d41` (12) · **Suite:** 6,407 portable passed / 0 failed / 2 xfailed.

This is the hand-off for round 7. It records three things the commit log alone
cannot: **which counting convention a number came from** (three pairs disagree
legitimately), **three acceptance criteria the captain got wrong** (so nobody
re-derives them), and **the working rules this round paid for**.

---

## 1. Numbers that exist in three conventions — do not compare across them

Every class below was measured by two or three people using different
instruments. The numbers disagree because the DENOMINATORS differ, not because
anyone is wrong. Quote the convention with the number, always.

| class | convention A | convention B | why they differ |
|---|---|---|---|
| interface-dispatcher revert sites | **87** (reviewer, gate toggled in-process over the resolved population) | **38 → 17 kept / 21 declined** (producer, the `GetStatus(default)` SUBSET only) | the producer's figure counted one method name, not the class; the reviewer later named two more VAs (`0x1800028a0` Dispose, `0x180003c80` SetException) |
| zero-first-argument guard calls | **33** (producer, 3,843 guard-helper caller ADDRESSES / 8,858 calls) | **14** (reviewer, 3,462 LIFTABLE caller METHODS / 5,467 calls) | address discovery vs liftable-method sets; 33 counts call sites, 14 counts methods |
| survivor generic leaks | **69 → 0** (producer, the audit's classifier) | **102 → 2** (reviewer, scope-aware census on a patched-identity A/B) | different leak definition; both agree on direction and on the final 2 being the `T[]` declines |
| extension `this` recovered | **845** (audit, SOURCE-accounted) | **1,011 = 1,007 marked + 4 byref declines** (metadata-proved) | source accounting misses rows with no source twin; the metadata figure is the real one |

Two more that are single-convention but easy to misread:
- survivors `CS0246` is **48 → 26**, not "x48 fixed": 26 remain, and 24 of those
  are the `float2` class (missing `using Unity.Mathematics`) which the generic
  work does not claim.
- The lock work changed **47** bodies (7 → real `lock`, 40 → single-exit
  `try/finally`). `Monitor.Exit` **count** is 270 → 216, but the count is not
  the invariant (see §2).

---

## 2. Three acceptance criteria the captain got WRONG

Recorded because each one cost a round trip and each will look reasonable to
the next person.

1. **"The pre-existing zero-first-argument guard calls will shrink."** They do
   not: 14/14/14 across fold-on / fold-off / arg-guard-off. They are
   **BINDER-era argument loss**, upstream of `narrow_null_edge`. Witness
   `2DC_ArrowSelection.Update` (mi 289, VA `0x180929200`) carried four
   `ThrowNullReferenceException(0)` in the tree yet lifts the real
   `this.cam.transform` under BOTH narrow modes. Round 7 must chase this in
   `_kill_stale` / `_bind` / `_flush_pending_calls`, not in the dec narrowing
   pass.
2. **"No method may have more `Monitor.Exit` than `Monitor.Enter`."** This is
   UNACHIEVABLE and was never true (104 methods before the fix, 57 after). It
   counts release TEXT, and MSVC inlines one copy per exit path:
   `EncodingHelper.InvokeI18N` is 1 `Enter` / 9 `Exit` over nine mutually
   exclusive arms of which one executes. Four of the residuals are
   compiler-generated finally helpers with `enter = 0` by construction. The
   meaningful invariants are: of the 47 changed bodies, **0** has
   `Exit > Enter`; and of the 56 residual `Exit > Enter` methods, **0** was
   touched.
3. **"222 `Type_N<...>` mixed generic spellings."** A false positive: the
   regex matched the COMPARISON operator in `data_188922050 <= Mathf.Epsilon`
   and `this._t_5__5 <= 1.0f`. The generics audit re-read every construct and
   found the shape does not exist, and that `private sealed partial class
   __c__259<T>` is metadata-faithful (Roslyn emits `<>c` nested-generic when
   the lambdas close over the type parameter; siblings even carry constraints).

---

## 3. Working rules this round paid for

1. **Never measure a build taken from a tree someone else is editing.** The
   round hit this three times: two stale pins (the `probe_slice` diff reported
   266 then 395 phantom changes, none attributable) and one build that picked up
   a teammate's mid-write module state (102 spurious
   `lift failed: 'dict' object is not callable` bodies; two identical re-runs
   and the baseline were clean). `probe_slice` now WARNS on a fingerprint
   mismatch (`49906fb`), and the correct attribution method is either an
   **in-process A/B** (neutralise the pass, lift twice) or a **clean
   `git worktree`** at a known commit.
2. **Attribute with a gate, not with a number.** Every member this round
   isolated its own delta by toggling only its entry point. That is what made
   `102 → 2` and `87` trustworthy while four people shared one tree.
3. **`--only Name` is a SUBSTRING filter.** `--only Assembly-CSharp` also
   matches `Assembly-CSharp-firstpass`, so that build carries 2 images. On
   Limbus it is 99.8% of the tree (~5 CPU-hours); there is no small image to
   slice, so "partial" there means a **deterministic `--max-methods` prefix**
   or an in-memory pass.
4. **A pin is a round-close baseline, not a live instrument.** Re-pin from the
   tree under test before trusting `--diff`.

---

## 4. Round-7 queue, ordered by (count × provability) / risk

| # | item | size | evidence already gathered |
|---|---|---|---|
| 1 | **Binder-era argument loss** — the zero-first-argument guard class | 14 methods / 33 sites (two conventions) | witnesses named above; root cause located in `_kill_stale` / `_bind` / `_flush_pending_calls` |
| 2 | **Delegate invocation through the vtable slot** `((byte*)d+0x18)[0]()(d.method_code, args…, d.method)` → `recv(args)` | 2,246 whole-tree sites; 170 unitask + 62 survivors methods | rank 1 of `docs/audit-source-diff-r5.md`; needs one new proof (closed delegate TypeDef, `entry = method_ptr`, plumbing args stripped) |
| 3 | **`_subst_closed` declines SZARRAY-of-parameter** → last 2 generic leaks | 2 sites, CS0246 −2 | teach `0x1d/0x0f/0x10` or route via `_closed_szarray_row`; verified at `FormulaParser.cs:454` and `SkillManager.cs:39` |
| 4 | **`typeof(X).field` static spelling** | 2,480 whole-tree sites (1,249 + 702 + 529) | binding errors the parse gate cannot see |
| 5 | **`_iface_resolve_target` has no receiver gate** — same class F1 fixed for the dispatchers | 15 limbus / 18 unitask lines | `(((byte*)obj5 + 0xf8)[0]).GetActivatedBuffTurn(...)` |
| 6 | **lock: close the two latent proof gaps** (gap statements excluded from the unused-token check; a flag written inside the protected body) + **~15 cheap folds** where the only "use" of the dropped capture is a bare `object objN;` / `bool flagN;` declaration + 9 blocked by funclet register recovery | 15 + 9 bodies | `tests/test_r6_lock_adversarial.py` has both gaps pinned as strict xfails |
| 7 | **Canonical shared-generic call text** prints `<object>` | 11 sites on the survivors AC image | `Enumerable.ToList<object>(...)`, `Instantiate<object>(...)`; declarations agree but lose the parameter-name coincidence |
| 8 | **Extend the metric population to generic instantiations** | 2,283 unitask stubs = 52% of pairs currently unscored | `docs/audit-generics-r6.md` §4: generic work cannot show in `call_f1`/`member_f1` at all until then |
| 9 | **Re-record `validation_reports/quality_baseline.json`** | — | its `member_f1` floor is stale by the round-5 tokenizer fix (0.3262 recorded vs 0.4567 real); the floor must be re-measured from a clean tree before it is quoted again |

Not in the queue on purpose: generic-shared BODY recovery (the 2,283 stubs are
honest `addr=0` rows and their declaration text matches source; recovering
their bodies is the generic-sharing model, not a one-round change), and the
`data_` card-mark guards and dead pointer-read locals, both of which have
recorded negative results in `docs/deficiency-analysis-2026-11-13.md`.

---

## 5. What the generics line actually is

The audit's honest verdict, worth repeating because the request that opened
this line was "thorough generic syntax support": **generic DECLARATIONS were
already essentially complete** — 781/13 generic-method pairs and 230/7
generic-type pairs agree on type-parameter count, with 0 `where` mismatches,
0 variance mismatches and 0 illegal constraints. What was missing was three
downstream facts: instantiation into declared types (fixed), `this`/`params`
in signatures (fixed), and the open-definition `typeof` form (fixed).

And the caveat that matters for expectations: **nothing in the generic table
materially moves source similarity.** This is a recompilability and shape
workstream (CS0246 48 → 26 and CS0305 1 → 0 on survivors AC). Until item 8
above lands, generic work cannot appear in `call_f1`/`member_f1` at all.
