# Round 9 audit — the 15 head-glue lock bodies: per-body evidence and a patch-grade plan

Read-only audit. Nothing in `il2cpp/`, `tests/` or `tools/` was changed; all
instruments and dumps are under `%TEMP%`. Every figure below names its tree.

## 0. Tree, population source, and instruments

**Tree.** `git rev-parse HEAD` =
**`6da2ee2c450f28fa7a0a353d9cf9dc46b12c0830`** (`Spec the next three lock shapes…`).
`git diff --stat 41bb5ae..HEAD -- il2cpp` is empty, so the decompiler source is
the same committed blob the round-9 audits used:
`il2cpp/dec/highlevel.py` git blob `077f12f9d8f3be276ef92b928924355a0433d5d4`
(sha256 of the file `94a39dba4d233ebf30b13ee85e9194e65099e4722842ba12c15f59dab29151d6`)
and `il2cpp/dec/sugar.py` git blob `efff7258d5f7cbbecc8a1d4117f6d612f431bd41`.
To avoid reading the captain's and lock-fixer's uncommitted edits, all lifts ran
against a **clean detached worktree** `%TEMP%/r9_headwt` at that HEAD (`git
worktree add --detach`, no refs moved). Fixture = unitask only (metadata
`447bfa59…625a9a4de`, binary `b072436c…f7e952836`, 32,396 MethodDefs / 24,643
addressed), loaded in-process through that worktree's `corpus_common.load`.
**No full export, no fixture tree written.** The working tree's uncommitted D3b
edit to `_lock_tail_dead` is excluded and did not affect these measurements.

**Population source (scripted, named).** The 16 bodies are lock-fixer's
decomposition in `%TEMP%/r9_decompose2.txt` (itself produced by
`%TEMP%/r9_decompose2.py`, spying on `_lock_tail_dead`, `_lock_pure_stmt`,
`_lock_monitor_proved` and `_lock_dead_tokens` over all 360 unitask Enter
callers at HEAD). It reports `candidates=360 folds=14 ok_bodies=21
ok_decisions=21`, `ok_and_fold=5 ok_not_fold=16 fold_no_ok=9`. The 16
OK-but-unfolded bodies are the population of this task: **15 head-glue** (11
class-init guards, 2 field stores, 1 flag test, 1 shared-body call) plus
**mi 24736**, which is refused at `_lock_dead_tokens`, not by head glue.
I re-derived every one of the 16 at current HEAD with
`%TEMP%/r9_headglue_gates.py` (spies on `_lock_try_fold` and `_lock_pure_stmt`,
capturing the head **as the lock pass sees it**, which is not the final text),
`%TEMP%/r9_headglue_facts.py` (full statement list + soundness facts), and
`%TEMP%/r9_headglue_dump.py` (final text). Results agree with lock-fixer's
decomposition on all 16 mi's and all refusing gates.

**Line numbers** are from the committed blob above
(`git cat-file -p HEAD:il2cpp/dec/highlevel.py`). Coordinates expire
(round8-backlog §3); function names are the durable pin.

## 1. The per-body table (all 16, HEAD `6da2ee2`)

"Head @gate" is the verbatim `head = st[tri+2:tri+2+ei]` slice that
`_lock_try_fold:872` hands to `_lock_pure_stmt:875`. The refusal is at
`highlevel.py:876-877` (`if t is None: return None`) in **every** row except
mi 24736. The "final" column says whether the refusing construct survives in
the finished lift — it is the evidence that the tree already decided the
construct is bookkeeping.

| mi | owner.name | VA | refusal | head @gate (verbatim); `…` = remaining pure head | guard in final text? |
|---:|---|---|---|---|---|
| 532 | `TimeZoneInfo.GetSystemTimeZones` | `0x180d5c7b0` | `_lock_pure_stmt:496-497` | `if (!(*(typeof(System.TimeZoneInfo) + 0xe0) != 0))` / `{` / `object obj3 = il2cpp_runtime_class_init(typeof(System.TimeZoneInfo));` / `}` / `object obj4 = System.TimeZoneInfo.s_cachedData;` / `object obj5 = obj4;` / `object obj6 = obj4;` / `bool flag1 = false;` / `int num1 = 0;` / `object obj8 = &flag1;` / `object obj9 = &obj6;` | **no** (0 lines with `0xe0`) |
| 1842 | `Random.GenerateSeed` | `0x180e5f0f0` | `_lock_pure_stmt:496-497` | same 4-line guard for `System.Random` (temp `obj8`) / `obj4 = System.Random.s_globalRandom;` / `int num3 = 0;` / `object obj10 = &flag1;` / `object obj11 = &obj4;` | no |
| 2760 | `LocalDataStoreMgr.CreateLocalDataStore` | `0x180e701b0` | `_lock_pure_stmt:507 → _lock_decl_token:473` (dotted lhs) | `obj2.m_Manager = this;` / `System.LocalDataStoreElement[] obj3 = sub_1801c0840(…);` / `obj2.m_DataTable = obj3;` / `System.LocalDataStoreHolder obj4 = new System.LocalDataStoreHolder();` / `obj5 = obj4;` / `obj4.m_Store = obj2;` / `bool flag1 = false;` / `sub_180299ac0/*shared body, 2173 candidates*/(0);` / `int num3 = 0;` / `obj7 = &flag1;` / `obj8 = &obj1;` | n/a |
| 2763 | `LocalDataStoreMgr.AllocateNamedDataSlot` | `0x180e700c0` | `_lock_pure_stmt:507 → _lock_decl_token:476` (no `=`, bare call) | `object obj4 = 0;` / `bool flag1 = false;` / `sub_180299ac0/*shared body, 2173 candidates*/(0, name);` / `int num1 = 0;` / `obj6 = &flag1;` / `obj7 = &obj3;` | n/a |
| 5156 | `RemotingConfiguration.IsActivationAllowed` | `0x180d7a650` | `_lock_pure_stmt:496-497` | 4-line guard for `System.Runtime.Remoting.RemotingConfiguration` (temp `obj2`) / `obj3 = …channelTemplates;` / `bool flag1 = false;` / `int num1 = 0;` / `obj5 = &flag1;` / `obj6 = &obj3;` | no |
| 5157 | `RemotingConfiguration.IsRemotelyActivatedClientType` | `0x180d7a780` | same | guard temp `obj4`, then `obj5 = …channelTemplates;` / `…` (same pure tail) | no |
| 5158 | `RemotingConfiguration.IsWellKnownClientType` | `0x180d7a900` | same | guard temp `obj4`, then `obj5 = …channelTemplates;` / `…` | no |
| 5230 | `RemotingServices.GetIdentityForUri` | `0x180d7ee80` | `_lock_pure_stmt:496-497` | 4-line guard for `RemotingServices` / `bool flag1 = uri.StartsWith("/");` / **`if (flag1)`** / `{` / `string obj3 = uri.Substring(1);` / `}` / `else` / `{` / `}` / `obj4 = …uri_hash;` / `bool flag2 = false;` / `…` | **yes** (other guards; head guard stripped) |
| 5240 | `RemotingServices.SerializeCallData` | `0x180d81300` | `_lock_pure_stmt:496-497` | 4-line guard (temp `obj14`) / `obj15 = …_serializationFormatter;` / `bool flag1 = false;` / `...` | no |
| 5241 | `RemotingServices.DeserializeCallData` | `0x180d7e410` | same | 4-line guard (temp `obj5`) / `obj6 = …_deserializationFormatter;` / `…` | no |
| 5245 | `RemotingServices.GetMessageTargetIdentity` | `0x180d7f1c0` | same | 4-line guard (temp `obj19`) / `obj20 = …uri_hash;` / `…` | no |
| 5610 | `AsyncResult.SyncProcessMessage` | `0x180d66490` | `_lock_pure_stmt:507 → _lock_decl_token:473` (dotted lhs) | **`this.reply_message = msg;`** / `object obj4 = this;` / `bool flag1 = false;` / `int num1 = 0;` / `obj6 = &flag1;` / `obj7 = &obj4;` | n/a |
| 6264 | `BinaryFormatter.GetTypeInformation` | `0x180da4830` | `_lock_pure_stmt:496-497` | 4-line guard for `…BinaryFormatter` (temp `obj7`) / `obj8 = …typeNameCache;` / `bool flag2 = false;` / `…` | no |
| 7870 | `CompareInfo.GetCollator` | `0x180dd9ca0` | same | 4-line guard for `System.Globalization.CompareInfo` (temp `obj15`) / `obj16 = …collators;` / `…` | no |
| 29208 | `UriParser.FindOrFetchAsUnknownV1Syntax` | `0x180f22190` | same | 4-line guard for `System.UriParser` (temp `obj10`) / `obj11 = …m_Table;` / `…` | no |
| 24736 | `UnitySynchronizationContext.Exec` | `0x181043f70` | **`_lock_dead_tokens:631, returns False`** (not head glue: `_lock_monitor_proved` = True, head all pure). Spied `pure_fail` is a body-level `obj2.Invoke();`, not the head | head all pure: `object obj2 = 0f;` / `object obj3 = 0;` / `obj4 = this.m_AsyncWorkQueue;` / `bool flag1 = false;` / `int num2 = 0;` / `obj6 = &flag1;` / `obj7 = &obj4;` | n/a |

For mi 24736 the kept text at line 42 is `object obj2 = num2;` — a **read of the
deleted `num2`**; `_lock_dead_tokens` correctly refuses it (genuine CS0103).
It is in the 16 but not in the 15 and is **out of this task's head-glue scope**;
do not fold it with a head rule.

## 2. The 11 class-init guards

### 2.1 One shape, captured verbatim at the gate

All 11 share an identical four-line block (the type name and temp number vary):

```
if (!(*(typeof(<T>) + 0xe0) != 0))
{
    object <tok> = il2cpp_runtime_class_init(typeof(<T>));
}
```

The comparison reads the cctor-state byte at `Il2CppClass + 0xe0` through a
`typeof(<T>)` klass value; the arm calls exactly that type's runtime init and
binds its (klass) return to a temp. Head and body name the **same** `typeof(T)`.
Temp/type per body (scripted, `%TEMP%/r9_headglue_facts.json`):

| mi | owner.name (short) | VA | temp | `typeof(T)` | Enter monitor after `_lock_resolve` | same T? |
|---:|---|---|---|---|---|---|
| 532 | `TimeZoneInfo.GetSystemTimeZones` | `0x180d5c7b0` | `obj3` | `System.TimeZoneInfo` | `obj4` → `System.TimeZoneInfo.s_cachedData` (one-copy peel) | yes, via peel |
| 1842 | `Random.GenerateSeed` | `0x180e5f0f0` | `obj8` | `System.Random` | `System.Random.s_globalRandom` | yes |
| 5156 | `RemotingConfiguration.IsActivationAllowed` | `0x180d7a650` | `obj2` | `…RemotingConfiguration` | `…RemotingConfiguration.channelTemplates` | yes |
| 5157 | `RemotingConfiguration.IsRemotelyActivatedClientType` | `0x180d7a780` | `obj4` | `…RemotingConfiguration` | `…channelTemplates` | yes |
| 5158 | `RemotingConfiguration.IsWellKnownClientType` | `0x180d7a900` | `obj4` | `…RemotingConfiguration` | `…channelTemplates` | yes |
| 5240 | `RemotingServices.SerializeCallData` | `0x180d81300` | `obj14` | `…RemotingServices` | `…_serializationFormatter` | yes |
| 5241 | `RemotingServices.DeserializeCallData` | `0x180d7e410` | `obj5` | `…RemotingServices` | `…_deserializationFormatter` | yes |
| 5245 | `RemotingServices.GetMessageTargetIdentity` | `0x180d7f1c0` | `obj19` | `…RemotingServices` | `…uri_hash` | yes |
| 6264 | `BinaryFormatter.GetTypeInformation` | `0x180da4830` | `obj7` | `…BinaryFormatter` | `…BinaryFormatter.typeNameCache` | yes |
| 7870 | `CompareInfo.GetCollator` | `0x180dd9ca0` | `obj15` | `System.Globalization.CompareInfo` | `…CompareInfo.collators` | yes |
| 29208 | `UriParser.FindOrFetchAsUnknownV1Syntax` | `0x180f22190` | `obj10` | `System.UriParser` | `…UriParser.m_Table` | yes |

The identity is the decisive soundness fact: **in every one of the 11 the guard
is the class-init bookkeeping for the very static field the Enter takes as its
monitor.** The source did not write the guard; it wrote the static access.

### 2.2 Why `_class_init_strip` did not remove these

Read from the committed `sugar.py`:

- `_CLSINIT_IF_RX` (`sugar.py:161-166`) accepts a compared token of
  `(typeof(…) | identifier).initialized`, or `*(<obj|num|flag|real>N + 0xe4|224)`
  with a temp/numbered receiver. `_CLSINIT_IF2_RX` (167-171) is the reversed
  comparand form. The head guards read `*(typeof(T) + 0xe0)`: the receiver is a
  `typeof(...)` expression, **not** a numbered temp, and the offset is **0xe0,
  not 0xe4**. Neither regex matches, so `_class_init_strip:939/942` never sees
  the guard, and `_clsinit_degenerate:847` (and its identity helper
  `_clsinit_is_klass_read:710`, which knows only `.initialized` and
  `*(k + 0xe4)`) is never called.
- The 4-line block is nonetheless stripped **later** in the pipeline: the
  final lift of all 11 has **zero** lines containing `0xe0` (scripted,
  `%TEMP%/r9_headglue_dump.json`, `final_guard_lines = []` for all 11). The tree
  has already decided it is compiler bookkeeping; it just decides after
  `_lock_sugar` runs (`structure.py:140` `_lock_sugar` vs `:145`
  `_class_init_strip`, with a final post-render drop in `build.py`). This is a
  **spelling + pass-order gap, not a semantic risk** (this also matches the
  archived control finding in `.agent-teams/archive/r9-free-model-trial/…`,
  fm-control's t11 message).

### 2.3 Minimal normalization and the soundness fact

**Right seam: `il2cpp/dec/highlevel.py`, not `sugar.py`.** A sugar.py fix would
need both a new spelling in `_clsinit_is_klass_read` **and** an empty-guard drop
available before the lock pass (today it is post-render only) — two coupled
changes in a pass that runs *after* the lock pass. The fold must see a pure head
at `_lock_try_fold:872`; only a highlevel.py predicate can give it that without
reordering the pipeline. Add a narrow block-classifier used by the head loop:

1. head line matches `^if \(!\(\*\(typeof\(([^)]*)\) \+ 0xe0\)\[0\] != 0\)\)$`
   (literal-0 comparand only);
2. the next three lines are exactly `{`, `object <tok> =
   il2cpp_runtime_class_init(typeof(<T>));`, `}` with the **same** `<T>`;
3. `<tok>` has no mention in `st[:tri]`, the protected body, or the post text
   (measured: 0 for all 11 — `temp_outside_guard = 0`);
4. the `+0xe0` byte has no **write** anywhere in the method, and every other
   mention is another guard head of the same shape (measured: 10 of 11 have
   further `0xe0` guards in the body, all of that same `if (!(*(typeof(X) +
   0xe0) != 0))` form — none is a value use; see §2.4);
5. after `_lock_resolve(st, enter_monitor, True)`, the monitor is a static field
   (or a one-copy peel to one) of the same `<T>` (§2.1 table);
6. the block is dropped only together with the fold; `_lock_dead_tokens`
   receives `<tok>` as a dropped token (it is unread, so it passes).

The head loop must **consume the four lines as one unit**, not just classify the
first line, or the `{`, init call and `}` would remain.

**Soundness fact, stated:** the compared value is the type's own cctor-state
byte; it is not written by the protected body; its only other mentions are
further compiler-generated init guards (also stripped from final text); the
init call names the guard's own `typeof(T)`; the init temp is dead; and the
guard exists because the Enter takes a static field of that same type. Dropping
the block therefore removes only runtime bookkeeping the source never wrote.
A body failing **any** of those facts declines.

### 2.4 Bodies that must decline under that fact (named)

- **mi 5230** `RemotingServices.GetIdentityForUri` `0x180d7ee80` has the same
  4-line guard, but its finally guard is
  `if (!(((byte*)typeof(…RemotingServices) + 0xe0)[0] != hashtable1[text1]))`
  — a **non-literal comparand** (`hashtable1[text1]`), i.e. a real value test,
  not a cctor flag. Fails fact (1)/(4): **decline**. It also has the real branch
  of §4.
- A constructed body with `object t = *(typeof(T) + 0xe0);` used after the
  guard, or with `*(typeof(T) + 0xe0) = x;` in the protected body, fails
  (3)/(4): **decline** (pin it).
- All 11 real bodies pass facts (1)–(6) as measured above; none is a decline.

## 3. The two field stores

### 3.1 mi 2760 — `obj2.m_Manager = this;` — **DECLINE**

`obj2` is `System.LocalDataStore obj2 = new System.LocalDataStore();` defined
**above** the try; the head then stores `this` into `obj2.m_Manager`. Searching
the whole gate-time statement list, `m_Manager` is mentioned **only** at that
one line — the stored field is never read in the emitted method. But the head
also contains a `new System.LocalDataStoreHolder()`, two further stores and an
unknown shared-body call `sub_180299ac0/*shared body, 2173 candidates*/(0);`.
So even a rule that keeps field stores before the lock leaves mi 2760 refused
by `new` and the call. **Recommendation: decline**; this body needs
head-to-body migration (plus an effect proof for the call), not a head-glue
rule. Do not relax `_lock_pure_stmt` for it.

### 3.2 mi 5610 — `this.reply_message = msg;` — **FOLDABLE ONLY WITH THE STORE KEPT**

This is a **real effect on a heap object**: an assignment to a field of `this`.
The rest of its head is pure (`obj4 = this; flag1 = false; int num1 = 0;
obj6 = &flag1; obj7 = &obj4;`). `reply_message` is mentioned **only** at that
line in the method; it is not read by the protected body, the finally, or the
joined text. Therefore the fold may proceed **only if the store is kept in
front of `lock (this)`** — dropping it would delete a source assignment.
This requires a new mechanism: split the head into "droppable pure glue" and
"kept effect statements" and emit the latter before the `lock (...)` line
(`_lock_try_fold:908`). This is a strictly larger change than the class-init
block rule; recommend it as a **second wave**, not in the same patch. It must
decline if the stored field is the monitor or is read anywhere in the surviving
text (a stored `this.lockobj = x` would change which monitor is locked).

Neither store may be *dropped* on the strength of "field not read in this
method": the store may be observed by code outside the method. The kept-store
route is the only sound one.

## 4. The flag test and the shared-body call

### 4.1 mi 5230 — `if (flag1)` — **DECLINE**

`flag1 = uri.StartsWith("/")` is a real source computation and `if (flag1) {
string obj3 = uri.Substring(1); } else { }` computes the key `obj3` used later
at `obj9[obj3]`. It sits inside the try, i.e. under the lock in the source;
moving it before `lock(...)` would shrink the critical section and change
observable behaviour. It is not droppable bookkeeping (the finally guard's
comparand is a hashtable load, §2.4). **Decline**, no fact to invent.

### 4.2 mi 2763 — `sub_180299ac0/*shared body, 2173 candidates*/(0, name);` — **DECLINE**

An unresolved shared-body call with 2,173 candidates and a real `name` argument.
There is no metadata/native fact that it is side-effect-free, and `_LOCK_CALL_RX`
would refuse a call-derived monitor anyway. It is the **same helper** that also
blocks mi 2760. **Decline**; do not mark one candidate pure by name or address.

## 5. Patch-grade plan

### 5.1 What is provably foldable and what owns it

| group | bodies | verdict | owner |
|---|---|---|---|
| 11 class-init guards | 532, 1842, 5156, 5157, 5158, 5240, 5241, 5245, 6264, 7870, 29208 | **FOLD** with one narrow block rule | `il2cpp/dec/highlevel.py` — head loop `_lock_try_fold:872-878` plus a new `_lock_clsinit_head` classifier next to `_lock_pure_stmt:489` |
| field store, kept | 5610 | foldable only with kept-effect head splitting — **second wave** | `il2cpp/dec/highlevel.py` `_lock_try_fold:872-908` |
| field store + call | 2760 | **DECLINE** | — |
| flag test | 5230 | **DECLINE** | — |
| shared-body call | 2763 | **DECLINE** | — |
| (dead tokens, out of scope) | 24736 | **DECLINE** at `_lock_dead_tokens` | — |

**Expected gained bodies: 11 on unitask (all listed), 0 changes to the other
five.** Survivors has not been re-censused here (task budget: fixtures only,
no new full run); the archived control's ~6 survivors mi's (827, 3408, 3411,
6810, 7196, 21852) are a **lower-bound lead, not a measured promise** — measure
them before asserting a survivors number.

### 5.2 Complete decline list

1. guard spelling not exactly `if (!(*(typeof(T) + 0xe0) != 0))` (a variable
   comparand, `== 0`, `0xe4`, a numbered receiver, a `.initialized` member) →
   decline (mi 5230's hashtable comparand; constructed variants).
2. block not exactly the four lines, or the init call names a different type →
   decline (source-shaped look-alike).
3. init temp read anywhere outside the block → decline (constructed: add a use
   of `<tok>` in the body).
4. `+0xe0` byte written, or mentioned in a non-guard-shaped statement → decline
   (constructed: `object t = *(typeof(T) + 0xe0);` used as a value).
5. Enter monitor not a static field of the same `T` after resolution → decline
   (the guard could be for an unrelated type).
6. any other head statement impure (call, `new`, field store, control head) →
   decline (mi 2760, 2763, 5230 stay unchanged).
7. the clause tail / flag / dead-token gates decline as they do today (mi 24736;
   all existing `_lock_tail_dead`, `_lock_flag_touched`, `_lock_dead_tokens`
   pins stay green).
8. a source-written `if (flag)` branch → decline (mi 5230).

Every admission is all-or-nothing: one failing fact keeps the whole region
byte-identical.

### 5.3 Pins (each fails if reverted, for its intended reason)

- `test_the_classinit_head_is_a_four_line_unit` — feed mi 532's exact gate-time
  `st` slice; assert the classifier consumes all four lines and the remaining
  head is pure. Revert the block classifier → the first line still refuses.
- `test_the_guard_type_names_the_enters_static_owner` — for each of the 11,
  assert `_lock_resolve(enter_monitor)` ends in a static field of the guard's
  `typeof(T)` (mi 532 via the one-copy peel). Revert the identity fact → fails.
- `test_the_init_temp_is_dead` — for each of the 11 assert zero mentions of
  `<tok>` outside the block; a constructed body with an extra use must decline.
- `test_a_nonliteral_comparand_declines` — mi 5230's
  `if (!(((byte*)typeof(…) + 0xe0)[0] != hashtable1[text1]))` must keep the body
  byte-identical. Revert the literal-0 check → wrong fold.
- `test_the_five_declines_stay` — mi 2760, 2763, 5230, 5610, 24736 bodies
  unchanged; the class-init rule alone must not touch them.
- `test_the_final_text_has_no_0xe0_line` — after the fold the emitted body has
  no `0xe0` and no `il2cpp_runtime_class_init` line (matches today's tree).
- `test_every_gained_body_names_the_pre_fold_monitor` — A/B arm reads the
  original Enter argument; assert 0 mismatches across the 11.

### 5.4 Measurement plan

- A/B: install the classifier in `_HighLevelMixin`, lift every unitask Enter
  caller (360) with and without it, using the same spy harness as
  `%TEMP%/r9_decompose2.py`. Expect `folds 14 → 25`, `changed bodies = 11`,
  `lost = 0`, `crashes = 0`, and the changed set exactly `{532, 1842, 5156,
  5157, 5158, 5240, 5241, 5245, 6264, 7870, 29208}`.
- Body hashes: record before/after sha256 per gained body in `%TEMP%`; the diff
  must be "delete the 4-line block, add `lock (<Enter monitor>)`", nothing else.
- Keep-declining witnesses: 2760, 2763, 5230, 5610, 24736 byte-identical; also
  the shape-D witnesses 2762/2766 (§6) and the round-8 tail pins.
- Re-run the portable lock tests (`tests/test_r8_lock_tail.py`,
  `tests/test_r8_lock_head_token.py`) — all must stay green.

## 6. Cross-check: is shape D a prerequisite for any of the 15?

**No — the two items are independent, and D must not be landed "for" this one.**

`docs/spec-lock-shapes-r9.md` §D normalizes `((byte*)T + 0)[0]` **in a finally
guard head / Exit monitor**; its four witnesses (2762, 2766, 3410, 3414) decline
later at `head_impure_glue`. The 15 head-glue bodies are refused at the **head of
the try** by `_lock_pure_stmt`, with completely different text: 11 four-line
class-init guards, 2 field stores, 1 `if (flag1)`, 1 shared-body call. A direct
check (`%TEMP%/r9_d_crosscheck.py`) over the gate-time heads of all 16 bodies
finds **zero** occurrences of D's pattern `((byte*)… + 0x0)[0]` in any of them.
Consequently:

- landing D does not move any of the 15 into a foldable state;
- landing the class-init rule does not make any D witness fold (their heads
  still contain the impure `sub_180299ac0(…)` call);
- the two patches touch different functions (`_norm_obj`/`_lock_mon` vs the
  `_lock_try_fold` head loop), have disjoint changed-body sets, and can be
  reviewed separately.

An implementer who lands D expecting head-glue gains will measure 0 gains
(already shown in spec §2.4) and should not do it.

## 7. Reproduction

```
git rev-parse HEAD                      # 6da2ee2c450f28fa7a0a353d9cf9dc46b12c0830
git worktree add --detach %TEMP%\r9_headwt HEAD
python %TEMP%\r9_headglue_gates.py       # heads at the lock gate + gate attribution
python %TEMP%\r9_headglue_facts.py       # soundness facts + full gate-time st
python %TEMP%\r9_headglue_dump.py        # final-text guard residue
python %TEMP%\r9_classinit_check.py      # all 0xe0 mentions are guard heads
python %TEMP%\r9_identity_check.py       # guard typeof == Enter static owner
python %TEMP%\r9_d_crosscheck.py         # D pattern absent from all 16 heads
# population: %TEMP%\r9_decompose2.txt / r9_decompose2.py (lock-fixer)
```

Only `docs/audit-headglue-r9.md` was written by this task.
