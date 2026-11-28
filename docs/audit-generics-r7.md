# Generic-syntax residual audit — round 7: generic METHODS construct by construct

**Date:** 2026-11-15 · **Author:** auditor-go (task t24) · **Deliverable:** this file only.
Read-only: no `il2cpp/`, `tools/`, `tests/` change, no commit; scratch under `%TEMP%`.
Measured on trees built from a **pinned snapshot of `HEAD`** (`git archive 7c56bff` →
`%TEMP%\r7_src`, fixtures junctioned), so no teammate's in-flight edit can contaminate a
number (round 6's stale-pin phantom-diff lesson).

Surface: **unitask** (`--fixture unitask --label r7_generic_audit_u`: 49 images, 3,596 type
files, **23,756 bodies, 0 failed, 0 structured fallbacks, 0 type-emit failures**; 3,547 `.cs`)
and **survivors-roguelike-kit** (`--only Assembly-CSharp`, which by substring also matches
`Assembly-CSharp-firstpass`: 293 type files, **1,857 bodies, 0 failed**). Limbus
(`out/limbus-live/r5_unitynull`, 25,318 files / 4,992,496 lines) is read only as a **scale
reference**; no Limbus build was run.

---

## 0. TL;DR — ranked residual list

| rank | construct / defect | verdict | measured (unitask / survivors) | provability | risk | code seam |
|---:|---|---|---|---|---|---|
| **1** | **`T[]` (SZARRAY-of-parameter) inside `_subst_closed`** — the last open-parameter leaks | **WRONG** (CS0246) | survivors **2 sites** (both leak `T[]`, both CS0246); unitask tree **107 sites**, **0 in the UniTask image**; Limbus AC **925 leaked declarations** (§5) | **high** — both witness sites already prove the instantiation (`GetComponentsInChildren<SkillCast>` prints it; `List<double>.ToArray()` yields `class_args=[double]` from the closed receiver); only the SZARRAY rebuild is missing | **low** — rebuild only on a closed element row (or the already-proved `object[]` covariance fallback), else keep today's text | `Il2Cpp._subst_closed` (`il2cpp/runtime/types.py:817`; add 0x1d, and the 0x10/0x0f pointee branches) + the row lookup already written for the lifter (`_closed_szarray_row`, `il2cpp/lifter/values.py:1565`) |
| **2** | **canonical shared-generic call text prints `<object>`** | **WRONG** (CS0311 ×5, contributes to CS0266/CS1503) | survivors **18** call sites; unitask **242** tree-wide (**154** in the source-bearing `UniTask` image, 88 in mscorlib/UnityEngine/TMP images); source explicit `<object>` calls **0** on both fixtures | **high for the rewrite direction** — the argument at the VAR/MVAR position has a closed tracked type at every sample read; the *decline* fallback (omit `<...>`) is compile-safe because today's `<object>` does not bind constrained methods | medium — overload resolution if the argument list is omitted; gate each rewrite on the constraint check + a compile run | `_argv_names` (`types.py:658`, the `'object'` fallback) + `Il2Cpp.generic_method_name` (`types.py:597`) for the text; `Lifter._call_instantiation_args` (`il2cpp/lifter/calls.py:1044`) for the proof |
| **3** | **`in` parameter modifier is never recovered — spelled `ref`** | **MISSING** (byref preserved, readonly semantics lost) | unitask **12** source occurrences, **0** `in` modifiers in the whole tree; survivors 0 | **needs a new proof** — `param_modifier` documents that the IL `[In]` flag alone does not prove C# `in` (`il2cpp/csharp.py:21`); a fix needs a stronger marker (e.g. the parameter's `InAttribute` row + not-Out, or a call-site rvalue) | low-medium (signature must agree with every call site) | `param_modifier` (`il2cpp/csharp.py:21`) + the signature `params` loop (`il2cpp/emitter.py:1090`) + the call-argument renderer |
| **4** | **explicit type arguments added where the source inferred them** | **MISSING** (faithfulness; legal C#) | **140** unitask / **118** survivors methods (`230`/`349` explicit sites in the output vs `84`/`167` in the source) | high but low value | low | the call renderer (`_call`'s MethodSpec branch) — emit the name without `<...>` when inference provably binds |
| **5** | **residual `this` declines on byref extension methods** (`this in T`) | **MISSING** | unitask **2** methods (`AsValueTask<T>(this in UniTask<T>)`) | high once row 3 decides `in` | low | the round-6 extension proof path (it declines byref) |
| **6** | **body constructs inside open generic definitions** (`default(T)`, `typeof(T)`, `(T)x`, `T?`, generic local functions) | **not observable** — the enclosing members are `addr==0` stubs | source occurrences: `default(T)` 3/2, `typeof(T)` 4/6, `(T)` casts 0/1 (unitask/survivors); output occurrences **0** | — | — | blocked by the generic-sharing body model (2,220 matched stub pairs, 539 of them generic); not a one-round item |
| **7** | special constraint spellings (`unmanaged`, `notnull`, `class?`, `default`, `allows ref struct`) | **not exercised** | fixture sources **0** each; Limbus AC **0** each; `new()` 26 / `struct` 5 exist and are emitted from the flags word | — | — | `_where_clause` (`il2cpp/emitter.py:145`) already handles `class`/`struct`/`new()`/interface/base-class and declines the rest |

Everything else on the task's construct list is **CHECKED-AND-FINE** and is enumerated with a
witness in §2: generic-method declarations and their type-parameter lists, constraint
clauses, `out T`/`ref T` signatures, `T[]` **in signatures**, `List<T>`/`Dictionary<K,V>`,
variance on interface parameters, explicit interface implementations of generic interfaces,
generic base lists, nested generic types / mirrored owner prefixes, `<>c__N<T>` closure
classes, and the `typeof(OpenGeneric<>)` fix from round 6 (CS0305 is now 0).

---

## 1. Instruments (each number below names one of these)

| # | instrument | file | what it answers |
|---|---|---|---|
| I1 | construct comparator | `%TEMP%\r7_constructs.py` | parses source and tree (tree-sitter-c-sharp), pairs matched methods (stub bodies and compiler-transformed bodies excluded), and reports per-construct **both / MISSING (source has it, output does not) / EXTRA (output has it, source does not)** with method tags |
| I2 | open-parameter leak scanner | `%TEMP%\r7_leak_scan.py` | linear brace-scope scan; a declaration whose **type text** contains a bare parameter (`T x`, `T[] x`, `List<T> x`, `T? x`, `ref T x`) is a leak when no enclosing header introduces that name; type-parameter names are unioned over **all** `<...>` groups on the declaration line (a return type may be generic before the parameter list) |
| I3 | declaration comparator | `%TEMP%\r6_generic_compare.py` (round-6 instrument, re-run here) | type-parameter counts (methods and types, arity-keyed), constraint sets (namespace-normalized), variance, `this`/`params` modifiers, explicit call-argument counts, stub accounting |
| I4 | Roslyn per-image gate | `%TEMP%\r6_compile_full.py` | `csc.dll` against the fixture's true `Managed` closure minus the image under test; every diagnostic |
| I5 | scale census | `%TEMP%\r7_scale_census2.py` | per-line, backtracking-safe construct counts over the Limbus AC tree (no source counterpart) |
| I6 | similarity metrics | `python tools/source_compare.py --fixture … --label …` | current `call_f1`/`member_f1`/`shape_cos` |

Every count is a sum over **matched source methods** unless it is explicitly labelled
"tree-wide" or "scale". Witnesses are quoted with source `file:line` and output `file:line`
(a fixture source path is relative to `fixtures/<id>/src`; an output path is relative to the
built tree).

---

## 2. Construct-by-construct answers

Legend for the three questions demanded by the task: **S** = occurs in fixture source?
**O** = occurs in our decompiled output? **V** = verdict when they differ
(MISSING / WRONG / DIFFERENTLY SPELLED BUT EQUIVALENT). "n/e" = not exercised by the two
fixtures.

### 2.1 Generic method declaration & signature (`T M<T>(...)`)

| | unitask | survivors |
|---|---:|---:|
| S: generic methods in source (player-build files) | **789** | **13** |
| O: generic methods emitted, source-bearing image | 1,174 (all images) | 13 |
| matched pairs carrying type parameters (I3) | **781** | **13** |
| type-parameter-count mismatches after reading | **0** (2 raw — artefacts) | **0** |
| `where`-clause mismatches | **0** | **0** |

**V: CHECKED-AND-FINE.** The two raw count mismatches were read and are overload-pairing
artefacts: `UniTaskExtensions.GetAwaiter/1` — both `GetAwaiter<T1…T14>` and
`GetAwaiter<T1…T15>` exist and are correct (`out/…/UniTask/…/UniTaskExtensions.cs:624,628`),
the greedy matcher crossed them. Witness for the declaration shape (`TaskPool.cs` 66-68
source → `TaskPool_2.cs` 6 output):

```csharp
// SRC .../Runtime/TaskPool.cs:66-68          // TREE .../UniTask/Cysharp/Threading/Tasks/TaskPool_2.cs:6
public struct TaskPool<T>                     public partial struct TaskPool<T>
    where T : class, ITaskPoolNode<T>             where T : class, ITaskPoolNode<T>
```

### 2.2 Explicit instantiation call text (`M<int>(x)` vs `M(x)`)

| direction | unitask | survivors | verdict |
|---|---:|---:|---|
| S explicit call sites / methods | 84 / 84 | 167 / 103 | — |
| O explicit call sites / methods | 230 / 219 | 349 / 202 | — |
| **added where source inferred** | **140** methods | **118** | **MISSING** (faithfulness; legal C#) |
| **dropped where source had them** | 2 | 7 | **no verified defect** — all 9 flags read (iterator wrappers 4, unresolved `sub_` calls 2, one partial resolution, one lost-parens call) |

Witness for the added direction (compiler-generated state machine; every async body shows it):

```csharp
// TREE .../CancellationTokenExtensions.cs:25
obj10.Start<Cysharp.Threading.Tasks.CancellationTokenExtensions._ToCancellationTokenCore_d__6>(ref tStateMachine1);
```

**V: MISSING (added direction only).** C# inference binds the source form; printing the
argument is unfaithful but compiles. No dropped-argument defect exists on either fixture.

### 2.3 Generic method on a generic type (`C<T>.M<U>`)

S: **0** occurrences (grep for `\b\w+<[^<>()]*>\.\w+<[^<>()]*>\(` over both fixture sources).
O: the `<object>` calls of §2.4 are methods on *non-generic* owners (`TweenSettingsExtensions`,
`AsyncTriggerExtensions`) or `Type.Method` with type-level arguments; none is a
method-level generic on a generic receiver.
**V: n/e** — the construct does not occur in the fixture sources.

### 2.4 Type arguments on emitted calls: the fabricated `<object>`

This is the construct behind rank 2; full detail in §3.2. Summary:

| | unitask | survivors |
|---|---:|---:|
| S: explicit `<object>` call sites | **0** | **0** |
| O: method-call sites whose type argument prints `object` | **242** tree-wide — **154** in the source-bearing `UniTask` image, 88 in mscorlib/UnityEngine/TMP images | **18** (AC 11, firstpass 7) |
| compile proof | 0 (UniTask image compiles with only CS8701 ×8) | **CS0311 ×5** = `OnComplete<object>` ×3 (RushStateNode.cs:75/112/186, `where T : Tween`) + `AddComponent<object>` ×2 (TMP_ExampleScript_01.cs:25/30, `where T : Component`) |

Witness pairs (source → output):

```csharp
// SRC Triggers/MonoBehaviourMessagesTriggers.cs:31
return GetOrAddComponent<AsyncFixedUpdateTrigger>(gameObject);
// TREE .../Triggers/AsyncTriggerExtensions.cs:14
return Cysharp.Threading.Tasks.Triggers.AsyncTriggerExtensions.GetOrAddComponent<object>(gameObject);

// SRC Plugins/Demigiant/DOTween/Modules/DOTweenModuleUI.cs:32   (t: Tween/Tweener parameter)
t.SetTarget(target);
// TREE .../Assembly-CSharp-firstpass/DG/Tweening/DOTweenModuleUI.cs:561
return TweenSettingsExtensions.SetTarget<object>(tweener1, obj9.target);

// SRC TMPro/Examples/TMP_ExampleScript_01.cs:30
m_text = GetComponent<TextMeshPro>() ?? gameObject.AddComponent<TextMeshPro>();
// TREE .../Assembly-CSharp/TMP_ExampleScript_01.cs:25
tmpText1 = textMeshPro1 ?? this.gameObject.AddComponent<object>();
```

**V: WRONG** — the instantiation is fabricated; with a constrained method it does not even
bind (`CS0311`), and with an unconstrained one it silently changes the result type
(`SetTarget<object>` returns `object`, hence the `CS0266`/`CS1503` tail).

### 2.5 Constraints on a method parameter

S (unitask): **19** generic methods carry `where` (all in the player-build source); survivors
**3**. The forms present are `class`, `class, <interface>`, `IEnumerator`, `where T : ITaskPoolNode<T>`;
the special spellings the task lists — `new()`, `struct`, `unmanaged`, `notnull`, `class?`,
`default`, `allows ref struct` — occur **0 times** in either fixture source (greps; and on
Limbus AC the census shows `unmanaged`/`notnull`/`class?` **0**, `struct` 5, `new()` 26).
O: 132 method `where` clauses tree-wide (unitask, all images), 3 survivors.
Matched-pair mismatches: **0** after namespace normalization (the one raw “missing” was
`IEnumerator` vs `System.Collections.IEnumerator`).

**V: CHECKED-AND-FINE** for the forms present; the exotic forms are **n/e**. `_where_clause`
(`il2cpp/emitter.py:145`) reads `struct`/`class` from `GenericParameterAttributes`, `new()`
from flag 0x10, the base/interface rows from the constraint array, and declines illegal
shapes — including the `System.Array`/`MulticastDelegate` CS0702 pair.

### 2.6 Generic parameter as `T[]`

S: yes — signatures (`EnsureCapacity<T>(ref T[] array, …)`, `Materialize<T>():
ValueTuple<T[], int>`) and bodies in generic definitions. O: signatures are recovered:

```csharp
// SRC .../Runtime/Internal/ArrayUtil.cs:34
public static (T[] array, int length) Materialize<T>(IEnumerable<T> source)
// TREE .../Internal/ArrayUtil.cs:19
public static ValueTuple<T[], int> Materialize<T>(IEnumerable<T> source)      // tuple spelling differs, equivalent
// TREE .../Internal/ArrayPoolUtil.cs:11 / ArrayUtil.cs:11
internal static void EnsureCapacity<T>(ref T[] array, int index, ArrayPool<T> pool)
```

Bodies/instantiation contexts leak the bare parameter — see §3.1 (the rank-1 defect).
**V: signature CHECKED-AND-FINE (tuple form DIFFERENTLY SPELLED BUT EQUIVALENT); body
occurrences WRONG (MISSING substitution).**

### 2.7 `List<T>` / `Dictionary<K,V>` / generic argument positions

S: yes (e.g. `List<KeyValuePair<IUniTaskSource, ValueTuple<…>>>`, `Dictionary<string, SkillCast>`).
O: yes; I1 reports **0** MISSING/EXTRA among matched bodies (2 `List<T>` and 14
generic-argument occurrences present on both sides), and I3 reports **0** signature-shape
mismatches beyond the GetAwaiter pairing artefact.
**V: CHECKED-AND-FINE.**

### 2.8 `ref T` / `out T` / `in T`

- `out T` and `ref T` are recovered: `ConcurrentQueue.TryDequeue(out T result)`,
  `ConcurrentDictionary.TryGetValue(TKey key, out TValue value)`,
  `GetGenericValueImpl<T>(int pos, out T value)` (multi-image tree, no fixture source);
  fixture-side declarations `TaskPool.TryPop(out T result)`, `Channel.TryRead(out T item)`,
  `ArrayUtil.EnsureCapacity<T>(ref T[] array, …)` match their source forms.
- **`in T` is never recovered**: 12 source occurrences on unitask (0 on survivors — the
  three survivor greps were comments), **0 `in` parameter modifiers in the entire tree**;
  the output spells `ref`:

```csharp
// SRC .../Runtime/UniTask.AsValueTask.cs:17 / :26
public static ValueTask AsValueTask(this in UniTask task)
public static ValueTask<T> AsValueTask<T>(this in UniTask<T> task)
// TREE .../UniTaskValueTaskExtensions.cs:17 / :33
public static ValueTask AsValueTask(ref UniTask task)
public static ValueTask<T> AsValueTask<T>(ref UniTask<T> task)      // also lost `this`

// SRC .../Runtime/AsyncLazy.cs:95          // TREE .../AsyncLazy.cs:150
void SetCompletionSource(in UniTask.Awaiter awaiter)   →   private void SetCompletionSource(ref UniTask.Awaiter awaiter)
```

**V: MISSING (byref-ness preserved, readonly `in` semantics lost; call sites are rendered
`ref`, so the tree compiles but a source caller passing an rvalue no longer can).**
`param_modifier` (`il2cpp/csharp.py:21`) documents the deliberate decline: “The In flag alone
does not prove C# readonly `in` semantics.” A fix needs a stronger proof (see §4 rank 3).

### 2.9 `default(T)` / `default!` / `typeof(T)` / `(T)x` / `T?`

| construct | S (fixture source) | O (emitted bodies) | verdict |
|---|---|---|---|
| `default(T)` | yes — unitask 3 (`UniTaskObservableExtensions.cs:460,518` + one more); survivors 2 (`VariableSlot.cs:40,55`) | **0** in any emitted body | **not observable**: the enclosing generic *methods* are `addr==0` definitions → stub bodies |
| `default!` | 0 (both fixtures) | 0 | n/e |
| `typeof(T)` | yes — unitask 4 (`AsyncReactiveProperty.cs:82,400` + two more); survivors 6 (`BlackboardTable.cs:127,135,151`; `VariableSlot.cs:31,50,54`) | **0** `typeof(T)` in any emitted body | **not observable** (same stub reason); nested construct `typeof(OpenGeneric<>)` *is* fixed — see §2.14 |
| `(T)x` cast | yes — survivors 1 (`VariableSlot.cs:50` `(T)Convert.ChangeType(...)`); unitask 0 | **0** `(T)` casts in lifted bodies | **not observable** (same) |
| `T?` (nullable parameter) | **0** in both fixture sources | 0 | n/e |

The reason is structural and measured: in the unitask tree, **2,220** matched source methods
have stub bodies, **539** of them generic-definition members (I3); a generic *definition*
type is emitted once with `throw new NotImplementedException("Method body was not recovered.")`
for every member (witness: `AsyncReactiveProperty<T>` at
`out/…/UniTask/Cysharp/Threading/Tasks/AsyncReactiveProperty.cs:11`, members at :20/:24/:29).
No body exists in the binary for an open definition, so these constructs cannot be judged —
they are a **coverage gap** (rank 6), not a wrongness.

### 2.10 `T?` for reference vs struct parameter

S: 0 (neither fixture has a nullable generic parameter). O: 0 in the fixture images;
Limbus AC census: **0**. **V: n/e.**

### 2.11 Generic local function

S: **0** in both fixtures (tree-sitter probe for `local_function_statement` with `<...>`;
the earlier regex hits were lambda/return statements). O: 0. **V: n/e.**

### 2.12 Generic lambda / `<>c__N<T>` closure classes

S: lambdas inside generic members exist in source, but the compiler rewrites them; the
*observable* shape is the generated closure type. O: `private sealed partial class __c__0<T>`
(`out/…/UniTask/…/UniTaskExtensions.cs:1698`), `__c__19<T>` (:1717), `__c__2<T>` (:1736);
survivors source images: 0. Declarations carry their own `<T>` and their constraints
(round-6 witness: `__c__1<T> where T : DailyLoginSlotUIBase` in Limbus). I3: 0 arity
mismatches. **V: CHECKED-AND-FINE** (compiler-generated shape, metadata-faithful;
`private sealed partial class __c__259<T>` was already proven correct in round 6).

### 2.13 Explicit interface implementation of a generic interface

S: yes — `Channel.cs:332 bool IUniTaskSource<bool>.GetResult(short token)`;
`IUniTaskSource.cs:77/82/87 System.Threading.Tasks.Sources.IValueTaskSource<T>.GetStatus/GetResult/OnCompleted`.
O: yes, and correct:

```csharp
// TREE .../UniTask/AsyncUnityEventHandler_2.cs:69 / IUniTaskSource_2.cs:20,24
T IUniTaskSource<T>.GetResult(short token)
ValueTaskSourceStatus IValueTaskSource<T>.GetStatus(short token)
T IValueTaskSource<T>.GetResult(short token)
```

**V: CHECKED-AND-FINE.** (The 8 `CS8701` default-interface-method errors on the UniTask image
are a reference-profile artefact — the netstandard2.1 closure does not allow default
interface implementations — not a generic-syntax defect.)

### 2.14 `typeof(open generic)` (round-6 fix, verified)

S: `typeof(VariableSlot<>)` (`survivors …/TypeRegistry.cs:169`). O: round 6 fixed the
`typeof(OpenGeneric<>)` spelling; the current survivor compile has **CS0305 = 0** (was 1),
and the emitted `typeof(T)`-family sites are listed in §2.9 (bodies are stubs).
**V: CHECKED-AND-FINE (fixed).**

### 2.15 Generic operator / generic constructor name / generic delegate / event

- Generic *operator*: C# forbids type parameters on operators; S 0, O 0. n/e.
- Generic *constructor name*: ctors cannot declare type parameters; the unitask metadata has
  0 generic `.ctor` rows (round-6 metadata check). n/e.
- Generic *delegate declaration*: S **0** on both fixtures; O 38 tree-wide, all in BCL images
  (`Func<…>`, `Action<…>`). The construct is emitted correctly where it occurs, but the
  fixture source does not exercise it. **V: n/e (emitter path CHECKED-AND-FINE).**
- Generic *event*: S 0, O 0. n/e.

### 2.16 Generic base class in the base list

S: yes — 328 generic base-list occurrences on unitask, 28 on survivors. O: 899 / 55
tree-wide (the delta is image coverage: BCL/UnityEngine types absent from the fixture
source). I3 signature-shape check: 1 raw artefact (the GetAwaiter pairing), 0 real diffs.
**V: CHECKED-AND-FINE.**

### 2.17 Variance on interface type parameters

S: 4 interfaces (`IUniTaskAsyncEnumerable<out T>`, `IUniTaskAsyncEnumerator<out T>`,
`IConnectableUniTaskAsyncEnumerable<out T>`, `IUniTaskSource<out T>`); survivors 0.
O: `public partial interface IUniTaskAsyncEnumerable<out T>`
(`out/…/UniTask/…/IUniTaskAsyncEnumerable.cs:8`); I3: **0** variance mismatches on matched
pairs. Limbus AC scale: 1 `in`, 0 `out` (census). **V: CHECKED-AND-FINE.**

### 2.18 Nested generic types and mirrored owner prefixes

S: yes. O: yes; arity-keyed matching works (round-6 evidence re-verified: `CombineLatest`
arities 3…16 present, e.g. `CombineLatest_14.cs:12` = `CombineLatest<T1…T15,TResult>`);
generic-type pairs 230 (unitask) / 7 (survivors) with **0** type-parameter-count mismatches;
closure/nested generics (§2.12) carry their own suffix. **V: CHECKED-AND-FINE.**

---

## 3. The two carried-over items

### 3.1 `_subst_closed` declines SZARRAY-of-parameter — rank 1

**Measured.** Survivors source-bearing images: exactly **2 leaks**, both `T[]`, both a
`CS0246` on the current compile — the same two sites the round-6 backlog names.
Unitask tree: **107** leak sites, **0 in the UniTask image**; per image: mscorlib 64,
`Unity.TextMeshPro` 15, `UnityEngine.TextCoreTextEngineModule` 13,
`UnityEngine.UIElementsModule` 5, `UnityEngine.UI` 4, `UnityEngine.CoreModule` 2,
`System` 2, `Mono.Security` 1, `Assembly-CSharp` 1 (images with no fixture source).
Limbus AC (I2 on `out/limbus-live/r5_unitynull`): **925 leaked declarations**
(1,670 candidates, 745 legit); the 80 retained samples are 78 `T[]` shapes, e.g.
`T[] valueArray1 = obj6.GetComponentsInChildren<Renderer>(true);`
(`Assembly-CSharp\AbilityEffectObjList.cs:61`), so the SZARRAY class is the dominant leak
shape at scale.

Witnesses (source → output):

```csharp
// SRC survivors …/Scripts/System/Skill/SkillManager.cs:33
var skillCasts = GetComponentsInChildren<SkillCast>();
// TREE Assembly-CSharp/RGame/RoguelikeKit/SkillManager.cs:39        (CS0246: T)
T[] valueArray1 = this.GetComponentsInChildren<SkillCast>();

// SRC survivors …/RSOFramework/CommonStat/…/FormulaParser.cs:221,230
var args = new List<double>(); … values.Push(ApplyFunction(op.Value, args.ToArray()));
// TREE Assembly-CSharp/RGame/CommonStat/FormulaParser.cs:454        (CS0246: T)
T[] valueArray1 = list1.ToArray();
```

The unitask-side witnesses show the same root, with a *closed receiver*:

```csharp
// TREE …/mscorlib/Microsoft/Win32/RegistryKey.cs:159,167,170
private string[] InternalGetSubKeyNamesCore(int subkeys)
… ArrayPool<char> arrayPool1 = ArrayPool<char>.Shared;
  T[] valueArray1 = arrayPool1.Rent(256);          // T is ArrayPool<T>.T, class_args=[char]
```

**Mechanism.** `_hint_record_type` (`il2cpp/lifter/values.py:404`) asks
`_hint_closed_type(pt)` → `Il2Cpp._subst_closed(pt, class_args, method_args)`
(`il2cpp/runtime/types.py:817`). `_subst_closed` handles VAR/MVAR (0x13/0x1e) and
GENERICINST (0x15) but has **no branch for 0x1d SZARRAY (nor 0x10 BYREF / 0x0f PTR)**, so
`T[]` falls through to `_closed_type_key`, whose walk returns None on a VAR element, and the
whole substitution declines — even though `class_args`/`method_args` were proved
(`GetComponentsInChildren<SkillCast>` prints its argument; `List<double>.ToArray()`'s
receiver proves `[double]`; `ArrayPool<char>` proves `[char]`).

**Fix (implementable, decline-by-default).** Add the missing branches to
`_subst_closed`:

1. `te == 0x1d` (SZARRAY): substitute `type_from_ptr(data)` recursively; if the closed element
   is not None, rebuild the array type through a closed-row lookup with the same rule the
   lifter already uses for field types (`_closed_szarray_row`, `values.py:1565`: index
   `_szarray_by_elem` over `self.types`), or — only when the element is a proved reference
   type, the existing fix-133b rule at `values.py:1543-1548` — fall back to the binary's
   `object[]` row. Otherwise return None (today's text).
2. `te == 0x10/0x0f` (BYREF/PTR): substitute the pointee and rebuild the byref/ptr tuple
   (keep the caller's bit 29), else None.
3. Because the GENERICINST branch recurses through `_subst_closed` per argument, the same
   change automatically closes nested shapes (`IEnumerable<T[]>`, `Dictionary<K, T[]>`).
4. Move the SZARRAY row index next to `_subst_closed` (or expose it on `Il2Cpp`, e.g.
   `_szarray_row_for(closed_elem)` cached per instance) so the runtime helper does not depend
   on the lifter; keep `values.py`'s `_closed_szarray_row` as a thin call.

Test plan: the two survivors witnesses must change (`SkillCast[]`, `double[]`), the two
`CS0246` must disappear, and no other body may move (probe slice against a pinned baseline).

### 3.2 Canonical shared-generic call text prints `<object>` — rank 2

**Measured.** Source explicit `<object>` call sites: **0** in both fixtures (grep
`<\s*object\s*>\s*\(`, constructions excluded). Output method-call sites whose type argument
prints `object`: **survivors 18**, **unitask 242 tree-wide** — **154** in the source-bearing
`UniTask` image (0 in `UniTask.Linq`), 88 in mscorlib/UnityEngine/TMP images. The round-6
queue's “11 sites” is a pre-round-6 count; the current number is 18 on survivors.

Witnesses in other images follow the same shape (`ArrayPool<char>.Rent` → `T[]`;
`GetComponentsInChildren<Renderer>(true)` → `T[]` on Limbus).

**Mechanism.** `generic_method_name` (`il2cpp/runtime/types.py:597`) builds the call's
type-argument list from `_argv_names` (`types.py:658`), which renders `'object'` whenever an
argument pointer is unreadable (`out.append(self.type_name(t, depth+1) if t else 'object')`).
For a **canonical shared-generic MethodSpec** the argument row is exactly the canonical
`System.Object` placeholder, so the call text claims `T = object` at a site whose real
instantiation is known to the call's own arguments:

```csharp
// SRC Triggers/MonoBehaviourMessagesTriggers.cs:31 → TREE AsyncTriggerExtensions.cs:14
GetOrAddComponent<AsyncFixedUpdateTrigger>(gameObject)   →   GetOrAddComponent<object>(gameObject)
// SRC TMP_ExampleScript_01.cs:30 → TREE TMP_ExampleScript_01.cs:25
gameObject.AddComponent<TextMeshPro>()                    →   this.gameObject.AddComponent<object>()
```

**Compile proof:** survivors AC `CS0311 ×5` — exactly `OnComplete<object>` against
`where T : Tween` (RushStateNode.cs:75/112/186) and `AddComponent<object>` against
`where T : Component` (TMP_ExampleScript_01.cs:25); `SetTarget<object>` also changes the
result type (`CS0266` family).

**Fix (implementable, decline-by-default).**

1. **Proof first** — extend `Lifter._call_instantiation_args` (`calls.py:1044`) with an
   argument-driven branch: for a resolved generic method, when a declared parameter's type is
   VAR/MVAR at a position whose *argument expression* has a closed tracked type
   (`_hint_held_closed` / `slot_types` evidence in `values.py:431`), prove
   `method_args[ordinal] = that type`. This covers `SetTarget<T>(T t, …)`,
   `OnComplete<T>(T t, …)`, `Instantiate<T>(T original, …)`, `Contains<T>(IEnumerable<T>, T)`,
   `ToList<T>(IEnumerable<T>)` — every sample read. For `AddComponent<T>()` (no argument)
   there is no proof; that site must fall back to step 2.
2. **Stop fabricating** — in `_argv_names`, an argument that is unreadable **or** the
   canonical `System.Object` placeholder must mark the list *unproved*; `generic_method_name`
   then must not print `<…>` for an unproved list (print the bare method name, letting C#
   inference/binding decide) instead of `object`. Keep today's text when any argument is a
   *real* closed type (only fully-canonical lists are affected).
3. Ordering: apply the proof before the decline, and never mix a proved and a canonical
   argument in one list (decline to the unproved form instead of printing a half list).

Risk: an omitted `<…>` can change overload resolution; gate with the survivors compile
(`CS0311`/`CS0266` must not increase) and a probe-slice diff that must contain only the
`<object>` call lines.

---

## 4. Ranked implementation list (what round 8 should do, in order)

| rank | item | size | provability / risk | seam |
|---:|---|---|---|---|
| 1 | SZARRAY/BYREF/PTR branches in `_subst_closed` (§3.1) | 2 survivors leaks (CS0246 −2); 107 unitask tree sites; Limbus scale §5 | high / low | `il2cpp/runtime/types.py:817` (+ reuse `values.py:1565`) |
| 2 | canonical shared-generic `<object>` call text (§3.2) | 18 survivors + 154 unitask source-bearing-image sites; clears CS0311 ×5 and part of CS0266/CS1503 | high for the argument proof / medium for the omit-fallback | `calls.py:1044` proof; `types.py:597,658` text |
| 3 | `in` parameter modifier (byref + `[In]`-proof) | 12 unitask source occurrences, 0 recovered | needs a new proof (In flag alone declines by design) | `il2cpp/csharp.py:21`, `emitter.py:1090`, call-argument renderer |
| 4 | residual `this` on byref extensions (`this in T`) | 2 unitask methods | high once rank 3 decides `in` | the round-6 extension proof (declines byref today) |
| 5 | explicit call-arg fidelity (added direction) | 140 unitask / 118 survivors methods | high / low value | call renderer's MethodSpec branch |
| 6 | open-definition bodies (`default(T)`, `typeof(T)`, `(T)`, `T?`, generic local fn) | 2,220 stub pairs, 539 generic — unobservable | blocked (generic-sharing model) | not this round |
| 7 | exotic constraints (`unmanaged`/`notnull`/`class?`) | 0 in fixture sources, 0 on Limbus AC | n/e | no action; `_where_clause` already declines safely |

**Explicit non-actions.** Generic declarations, type-parameter lists, `where` clauses,
variance, nested generic types, explicit generic-interface implementations, generic base
lists, `<>c__N<T>` closures and `typeof(OpenGeneric<>)` are CHECKED-AND-FINE (§2); do not
re-open them without a new witness.

---

## 5. Scale reference (Limbus AC, no source — census only)

`out/limbus-live/r5_unitynull`, 25,318 files / 4,992,496 lines, per-line safe census (I5):

| construct | occurrences |
|---|---:|
| `T[]`-shaped text | 721 |
| explicit generic-interface implementation `IFoo<…>.Bar(` | 642 |
| `where T : new()` / `struct` / `class` | 26 / 5 / 30 |
| `where T : unmanaged` / `notnull` / `class?` | **0 / 0 / 0** |
| variance `in` / `out` on an interface parameter | 1 / 0 |
| generic delegate declaration | 6 |
| `<>c__N<T>` closure class | 5 |
| nested generic declaration (indented) | 47 |
| `out T` / `ref T` / `(this )?in T` parameter | 7 / 6 / 0 |
| `default(T)` / `typeof(T)` / `(T)` cast / `T?` / `default!` | 0 / 0 / 0 / 0 / 0 |

(`T[]` 721 is an occurrence count, not a defect count: it includes legitimate declarations of
generic members such as `public T[] ToArray()`; the *leaked* subset is §3.1's scan.)

Leak scan on the same tree (I2): **925 leaked declarations** (1,670 candidates / 745 legit;
the 80 retained samples are 78 T[] shapes). It is a
tree-wide census only (Limbus has no source), used to size the rank-1 fix beyond the
fixtures.

---

## 6. Compile evidence and metrics (current HEAD)

**Roslyn per-image, true `Managed` closure (I4):**

| image | files | syntax (true parse errors) | binding | generic-coded |
|---|---:|---:|---:|---|
| unitask `UniTask` | 301 | **0** | 8 | **0** — only `CS8701 ×8` (default interface methods; netstandard2.1 profile artefact) |
| survivors `Assembly-CSharp` | 280 | **0** (heuristic band `CS1615` 29 + `CS1729` 7 are binding codes) | 4,517 | **CS0246 ×26** (24 `float2` = missing `using Unity.Mathematics`, **2 = the `T[]` leaks of §3.1**), **CS0311 ×5 = the `<object>` fabrication of §3.2** (3 × `OnComplete<object>`, 2 × `AddComponent<object>`), CS8917 ×1; **CS0305 = 0** (round-6 `typeof` fix confirmed) |

**Similarity (I6, current HEAD):** unitask matched 1,327, `call_f1` **0.6378**,
`member_f1` **0.4567**, `shape_cos` **0.8441**, full recall 693; survivors matched 810,
`call_f1` **0.6686**, `member_f1` **0.298**, `shape_cos` **0.5864**, full recall 500.
Caveat: `member_f1` is **not** comparable across rounds — the round-5 tokenizer fix and
round-6's concrete-type substitution both moved it (unitask 0.3262 → 0.4567; survivors
0.3639 → 0.298 because substituted types add qualified type tokens); the recorded floor
(0.3262) is stale and must be re-measured from a clean tree before it is quoted
(`docs/round6-backlog.md` item 9). None of the ranked generic items is expected to move
`call_f1`/`member_f1`: they are recompilability/shape fixes (CS0246 −2, CS0311 −5), and the
**2,289** stub pairs reported by `source_compare` (I6) — **2,220** under the construct
comparator's slightly different pairing/filter (I3; 539 of them generic) — remain outside the
metric population either way.

---

## 7. Reproduction

```
# pinned source (HEAD at measurement time: 7c56bff)
git archive --format=zip -o %TEMP%\r7_src.zip 7c56bff
# … expand to %TEMP%\r7_src, junction fixtures/ to the repo's fixtures/, then:
cd %TEMP%\r7_src
python il2csharp.py --fixture unitask --label r7_generic_audit_u --workers 4
python il2csharp.py --fixture survivors-roguelike-kit --label r7_generic_audit_s \
        --only Assembly-CSharp --workers 4
# instruments (scratch, %TEMP%):
python r7_constructs.py fixtures/unitask/src out/unitask/r7_generic_audit_u r7_constructs_unitask.json unitask
python r7_leak_scan.py  out/unitask/r7_generic_audit_u r7_leak_unitask.json
python r6_generic_compare.py fixtures/unitask/src out/unitask/r7_generic_audit_u r7_cmp_unitask.json
python r6_compile_full.py . out/survivors-roguelike-kit/r7_generic_audit_s/Assembly-CSharp \
        fixtures/survivors-roguelike-kit/build Assembly-CSharp r7_compile_survivors_AC.json
python r7_scale_census2.py out/limbus-live/r5_unitynull r7_scale_limbus.json
python tools/source_compare.py --fixture unitask --label r7_generic_audit_u
```

Data files behind the tables: `%TEMP%\r7_constructs_{unitask,survivors}.json`,
`r7_leak_{unitask,survivors,limbus}.json`, `r7_cmp_{unitask,survivors}.json`,
`r7_compile_{unitask_UniTask,survivors_AC}.json`, `r7_scale_limbus.json`,
`r7_sc_{unitask,survivors}.json`.
