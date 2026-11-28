# The fabricated `<object>` type argument — seams, per-site truth, and the minimal provable rule

Round 7, rank 2 of `docs/audit-generics-r7.md`. **Design only: no code was changed.**
The question is not how to edit `generic_method_name`, it is what the call's explicit
type-argument list should say when the instantiation is not proved. `object` at least
compiles wherever no constraint rejects it, so a rule that prints a *wrong* argument is
worse than today's text, and this document is written to be falsified: every claim names
the command that produced it and the witness it rests on.

**Verdict up front.** The `<object>` is *not* "nothing was proved" — it is a readable
metadata row that literally names `System.Object`, which is IL2CPP's **canonical
sharing placeholder**, and the source has a different type at every witness. The
unreadable-row fallback in `_argv_names` has **zero** witnesses in either fixture. So
the honest minimal rule is:

> **(a) print the proved instantiation** when one of three channels proves it
> (argument position, the call's own hidden instantiation argument, or a
> consumer-type narrowing that survives a uniqueness gate);
> **(b) omit the list** only where `object` *provably violates the callee's own
> constraint* **and** no proof exists **and** omission cannot change binding;
> **(c) keep `<object>`** everywhere else — including every class-argument
> (type-spelling) position and every canonical-only definition.

Never print a *half* list, never print a type that fails the constraint, never let
omission pick a different overload.

---

## 0. How this was measured (re-runnable)

Everything below was measured on a **pinned private worktree** at `84d6569`
(`git worktree add --detach %TEMP%\t36wt HEAD`), never on the shared tree. Fixture
build inputs are immutable and were read from the main workspace by absolute path;
the *source* under test is the worktree copy.

| what | command |
|---|---|
| row-state census (canonical vs unreadable vs closed) | §0.1 |
| definitions with a canonical method spec, and their closed siblings | §0.2 |
| call-site census in a pinned build | §0.3 |
| source witness for "does the source ever spell `<object>`" | §0.4 |
| declared constraint of a callee, spelled as the emitter spells it | §0.5 |

### 0.1 Row-state census

```python
# python rows.py <fixture>   (WT = the pinned worktree, fixtures = main workspace)
import sys; WT=r'C:\...\t36wt'; sys.path[:0]=[WT, WT+r'\tools']
from corpus_common import load           # worktree copy of the loader
il = load(WT, <metadata>, <binary>)
import collections; c = collections.Counter()
for si in range(len(il.method_specs)):
    mdi, ci, mi = il.method_specs[si]
    for row in (ci, mi):
        if row is None or row < 0: c['no_inst'] += 1; continue
        tup = il._method_spec_type_args(row)      # types.py:683
        if tup is None: c['unreadable'] += 1; continue
        names = [il.type_name(t) for t in tup]
        o = sum(1 for n in names if n in ('object', 'System.Object'))
        c['canonical' if names and o == len(names) else ('mixed' if o else 'closed')] += 1
```

| fixture | specs | closed | canonical (all-`object`) | mixed (some `object`) | **unreadable** | no instantiation |
|---|---:|---:|---:|---:|---:|---:|
| unitask (v31) | 75,568 | 71,984 | **2,000** | 2,549 | **0** | 74,603 |
| survivors (v39) | 116,817 | 106,509 | **3,906** | 7,255 | **0** | 115,964 |

**The `if t else 'object'` fallback in `_argv_names` never fires** on either fixture.
Every `object` in the tree comes from a row that *is* `System.Object`.

### 0.2 Definitions with a canonical method spec (`probe3.py` in §7)

```python
groups = {}                       # MethodDef -> [(spec, class_state, class_names, method_state, method_names)]
# state(row) = none | unreadable | canonical | mixed | closed, via il._method_spec_type_args
# then: for every generic method def with >=1 canonical method spec,
#       split on whether a closed/mixed sibling spec exists.
```

| fixture | generic method defs with a canonical-`object` spec | with closed siblings (truth **in the metadata table**) | canonical only (truth **only in the native rgctx**) |
|---|---:|---:|---:|
| unitask | 209 | **203** (97.1%) | 6 |
| survivors | 667 | **556** (83.4%) | 111 |

### 0.3 Call-site census (pinned partial build at HEAD)

```
cd %TEMP%\t36wt
python il2csharp.py "<unitask metadata>" -o %TEMP%\t36\out_unitask --only UniTask
    -> 456 type files, 1,972 bodies lifted, 0 failed, 0 structured fallbacks
# case-SENSITIVE, `new X<...>(` excluded (a constructor type spelling is not a call argument)
grep -rE --include=*.cs '[A-Za-z_][\w.]*<(?:[^<>()]|<[^<>]*>)*\bobject\b(?:[^<>()]|<[^<>]*>)*>\s*\('
```

| tree | call-position `<…object…>(` | grouped by callee |
|---|---:|---|
| `out_unitask` (**this HEAD**, UniTask + UniTask.TMP/Addressables/DOTween images) | **154** | **154 × `AsyncTriggerExtensions.GetOrAddComponent<object>`** (one callee) |
| `out/survivors-roguelike-kit/r7_sf_new` (AC image, an earlier tree) | **29** | `DOTween.To<Vector3, object, PathOptions>` 12, `TweenSettingsExtensions.SetTarget<object>` 7, `TweenSettingsExtensions.OnComplete<object>` 5, `GameObject.AddComponent<object>` 2, `Enumerable.Contains<object>` 1, `Enumerable.ToArray<object>` 1, `Enumerable.ToList<object>` 1 |

Two corrections to the round-6 audit's numbers, both definitional rather than
contradictions: its “154 in the UniTask image” reproduces exactly, but the same tree also
has **20 class-argument-position** spells (`IEnumerator<object>.Current`) and its tree-wide
242 counts `new X<object>(…)` constructor spellings and mixed lists; and the survivors AC
image now has 29 (the audit's 18 was an earlier tree, and it did not count mixed lists like
`DOTween.To<Vector3, object, PathOptions>`).

### 0.4 Does the source ever spell it?

```
# PowerShell is case-insensitive by default: always pass -CaseSensitive
Get-ChildItem fixtures/unitask/src -Recurse -Filter *.cs |
  Select-String -CaseSensitive -Pattern '<\s*object\s*>\s*\('      -> 0
Get-ChildItem fixtures/survivors-roguelike-kit/src -Recurse -Filter *.cs |
  Select-String -CaseSensitive -Pattern '<\s*object\s*>\s*\('      -> 0
# and the stronger form, over all 503 game/plugin source files:
... | Select-String -CaseSensitive -SimpleMatch -Pattern '<object>'  -> 0
```

**0 explicit `<object>` call sites and 0 occurrences of the literal `<object>` at all**
in the two fixture source trees (503 `.cs` files) — the audit's claim holds in the
stronger form. `object` type arguments in the *decompiled tree* therefore come from
images whose source is not in the fixtures (mscorlib / UnityEngine / TMP / DOTween), i.e.
they cannot be source-witnessed here, which is exactly why §4 separates “loses a source
spelling” (empty) from “touches a framework instantiation” (must not happen).

### 0.5 Constraint of a callee, spelled as the emitter spells it

`Emitter._where_clause` over the MethodDef's generic container (`probe5.py`, §7):

| callee | declared parameters | constraint (metadata, as emitted) |
|---|---|---|
| `Cysharp.UniTask.Triggers.AsyncTriggerExtensions.GetOrAddComponent<T>` | `(GameObject)` | **`where T : UnityEngine.Component`** |
| `TMPro.TMP_DefaultControls.AddComponent<T>` | `(GameObject)` | **`where T : UnityEngine.Component`** |
| `DG.Tweening.TweenSettingsExtensions.SetTarget<T>` | `(T, object)` | **`where T : DG.Tweening.Tween`** |
| `DG.Tweening.TweenSettingsExtensions.OnComplete<T>` | `(T, DG.Tweening.TweenCallback)` | **`where T : DG.Tweening.Tween`** |
| `UnityEngine.Animator.GetBehaviours<T>` | `()` | **`where T : UnityEngine.StateMachineBehaviour`** |
| `System.Array.Empty<T>` | `()` | (none) |
| `System.Linq.Enumerable.First/ToArray/ToList/Contains<TSource>` | `(IEnumerable<TSource>, …)` | (none) |
| `DG.Tweening.DOTween.To<TObject, TPlugin, T>` | `(TObject, DOGetter/Setter…)` | mixed; `TPlugin` constraint not verified here |

The emitted declaration in the pinned build confirms the spelling end to end:

```csharp
// %TEMP%\t36\out_unitask\...\AsyncTriggerExtensions.cs
private static T GetOrAddComponent<T>(GameObject gameObject) where T : Component
{
    throw new global::System.NotImplementedException("Method body was not recovered.");
}
...
return Cysharp.Threading.Tasks.Triggers.AsyncTriggerExtensions.GetOrAddComponent<object>(gameObject);   // ×154
```

### 0.6 The sibling set of the witness callee, and the placeholder substitution

```python
mdi, ci, mmi = il.method_specs[68675]        # the spec the 154 sites print
n = len([s for s in il.method_specs if s[0] == mdi])                 #  78
args = {il.type_name(il._method_spec_type_args(s[2])[0])
        for s in il.method_specs if s[0] == mdi}                     #  78 distinct
'Cysharp.Threading.Tasks.Triggers.AsyncFixedUpdateTrigger' in args   #  True
```

**78 specs for one MethodDef, 78 distinct method arguments, and the source's
`AsyncFixedUpdateTrigger` is one of them** — yet the call site printed the 78th, the
canonical `object` one. The truth is *in the metadata table*; the printer picked the
placeholder row. And the placeholder is not confined to the printed list:

```python
il._subst_closed(<MVAR T>, None, (System.Object,))   ->  object     # verified
# _tail_subst_closed (calls.py:1102) feeds the same tuple for signature/return types,
# so the CALL'S RESULT type also becomes `object` -- the CS0266/CS1503 half of the defect.
```

---

## 1. Where the `<object>` comes from, seam by seam

There are three seams in the pipeline and only one of them *prints* into call text.

### 1.1 Seam A — `Il2Cpp._argv_names` (`il2cpp/runtime/types.py:294`, the fallback at `:322`)

```python
tp = b.qword(argv + k * 8)
t  = self.type_from_ptr(tp) if tp else None
out.append(self.type_name(t, depth + 1) if t else 'object')     # types.py:322
```

Two distinct conditions collapse to the same two characters:

* **A1, “nothing was proved”** — the argument pointer is 0 or `type_from_ptr` fails, so
  the renderer invents `object`. This is genuine fabrication.
  **Measured population: 0 rows in both fixtures** (§0.1). It is a latent branch, not
  the defect. (It is still worth keeping: an unreadable row must not raise.)
* **A2, “the metadata names it”** — the row is a readable `System.Object`. This is the
  whole population (§0.1). IL2CPP writes the canonical `System.Object` into the usage
  table for a generic method that is **shared across reference-type instantiations**;
  the real instantiation travels at run time in the hidden `RuntimeMethod*`/rgctx
  argument. The row is honest metadata, but it is *not the source's instantiation*.

### 1.2 Seam A′ — `Il2Cpp.generic_method_name` (`types.py:597`), the assembler

It reads the class instantiation (`carags`, `types.py:643`) and the method
instantiation (`margs`, `types.py:636`) and appends each as `<…>` (`:649`, `:653`).
This produces the two **positions** the rule must treat differently:

* **P1 — the method's own argument list**, i.e. `M<object>(…)` (1,972 bodies: 154 sites).
  Syntactically omissible: `M(…)` is valid C#.
* **P2 — a class-argument position inside a type spelling**, i.e. `List<object>.Add(…)`,
  `IEnumerator<object>.Current`, `Comparer<object>.Default` (20 sites in the pinned
  UniTask image, 27 in survivors AC). **Not omissible** — `List.Add(…)` is not a type.
  P2 is *not* the rank-2 defect and must not be touched by this rule; where a P2
  `object` is wrong, the fix belongs to the receiver's closed-type proof
  (`_recv_member_ty` / `_generic_class_args`), and many P2 `object`s are genuine
  (`Comparer<object>`, `IEnumerator<object>` from a non-generic `IEnumerable`,
  `ConditionalWeakTable<object, T>`).

### 1.3 Seam B — `Lifter._call_instantiation_args` (`il2cpp/lifter/calls.py:1044`)

The proof seam, and it **never prints**: it returns `(class_args, method_args)` only when
the rendered name is exactly the spec's own generic name or the receiver's closed generic
definition proves the class args, and `(None, None)` otherwise
(`if name is not None and name == self.il.generic_method_name(info[1])`, `:1074`).
It is already the right shape for a rule — evidence or silence.

Its consumer is the second, non-printing defect path worth naming — and it is *verified*,
not inferred:

```python
# il2cpp/lifter/values.py:456  _hint_closed_type          (declared PARAMETER types)
args   = self._hint_inst_args                    # from _call_instantiation_args
closed = self.il._subst_closed(ty, args[0], args[1])     # T := System.Object

# il2cpp/lifter/calls.py:1102  _tail_subst_closed         (signature + RETURN types)
inst = spec[1] if te == 0x13 else spec[2]
args = self.il._method_spec_type_args(inst)
actual = args[ordinal]                                   # System.Object
```

Because `System.Object` is a *closed* type, `_method_spec_type_args` accepts the
canonical row as a proof, so:

```
il._subst_closed(<MVAR T>, None, (System.Object,))  ->  object        # measured
callee return type T under spec 68675               ->  object        # measured
```

So the placeholder does two things at once: it prints `GetOrAddComponent<object>(…)`
**and** it types the call's result `object`. The second half is what widens assignments
and produces the audit's `CS0266`/`CS1503` tail. It is the same missing fact (the row is
a placeholder, not a proof) seen through a second seam, and the rule in §3 must be
applied at *both*: `_argv_names`/`generic_method_name` for the text, and the
`_subst_closed` callers for the types. Today's contract (“only a proven substitution
ever changes”) is right; what is missing is the *placeholder test*.

### 1.4 What the native code carries

For a shared instantiation the call passes its exact `RuntimeMethod*`. The lifter
already matches that argument for **identity** — `_tail_hidden_generic` (`calls.py:719`)
documents it: “IL2CPP passes the exact instantiation as an argument whose text is exactly
what `generic_method_name()` renders for it”. So the strongest proof channel exists and
is *in use for dispatch*, but it is **not** consulted when the call text's argument list
is rendered. That is the single largest gap between what is known and what is printed
(§3, channel C2). I did **not** verify in this task that the hidden argument's text is
reachable at the print site (my probe for it did not fire), so the implementation must
start by proving it on the five CS0311 witnesses; §6 lists it as the first open item.

---

## 2. What the truth is at each site

Fourteen witness sites across both fixtures. “Evidence available” is what the *decompiled
call* offers (not what the source says); the source witness is quoted only as ground truth.

| # | site (fixture) | printed | spec rows | constraint | evidence available | truth | source witness |
|---|---|---|---|---|---|---|---|
| 1 | `AsyncTriggerExtensions.GetAsyncAwakeTrigger` (unitask, mi 22103) | `GetOrAddComponent<object>(gameObject)` — the shape of all **154** sites | spec 68675: class none ∥ method `['object']`; the MethodDef owns **78 specs with 78 distinct arguments**, and the source's `AsyncFixedUpdateTrigger` **is one of them** (§0.6) | `where T : Component` | **77 closed sibling candidates** (the 78th is the printed canonical row), the enclosing `return` type, argument `GameObject` (no info), hidden rgctx (not read) | `AsyncAwakeTrigger` | `MonoBehaviourMessagesTriggers.cs:31 return GetOrAddComponent<AsyncFixedUpdateTrigger>(gameObject);`; decl. `AsyncTriggerExtensions.cs:48` |
| 2 | `TMP_ExampleScript_01.Awake` (survivors, mi 69712) | `this.gameObject.AddComponent<object>()` ×2 | canonical method arg; siblings hold the real components | `where T : Component` | **none**: zero parameters, no type argument anywhere in the call, assignment target `tmpText1` is itself `object`-typed | `TextMeshPro` / `TextMeshProUGUI` | `TMP_ExampleScript_01.cs:30 m_textMeshPro = gameObject.AddComponent<TextMeshPro>();` |
| 3 | `DOTweenModuleAudio` family (survivors) | `TweenSettingsExtensions.SetTarget<object>(tweener1, target)` ×7 | canonical method arg | `where T : Tween` | **argument 0** is the extension receiver `tweener1` with a closed tracked type | that receiver's type | `DOTweenModuleAudio.cs:28 t.SetTarget(target);` (inferred) |
| 4 | `RushStateNode.*` (survivors) | `TweenSettingsExtensions.OnComplete<object>(tweener1, callback)` ×5 | canonical method arg | `where T : Tween` | **argument 0** `tweener1`, closed tracked type | that receiver's type | `RushStateNode.cs:75/112/186 …OnComplete(…)` |
| 5 | survivors AC | `DOTween.To<Vector3, object, PathOptions>(…)` ×12 | **mixed** list: args 0/2 closed, arg 1 canonical | `TPlugin` constraint not verified | argument positions 0 and 2 proved; position 1 not | `TPlugin` unknown | — |
| 6 | unitask | `System.Array.Empty<object>()` | spec 63270, method `['object']`, 41 siblings | none | none (zero parameters) | varies per consumer | — |
| 7 | unitask | `Enumerable.First<object>(…)` | spec 69238, method `['object']`, 4 siblings | none | the parameter is `IEnumerable<TSource>` — the element type is *nested*; today `_subst_closed` declines SZARRAY-of-parameter (rank 1) | element type of the argument | — |
| 8 | unitask | `UniTaskCompletionSourceCore<object>.GetResult()` | **P2** class arg `['object']`, 68 siblings | none | receiver's closed type | not verifiable from fixture source (framework/plugin image); P2, so out of the rule's reach | — |
| 9 | unitask | `Dictionary<int, object>.TryGetValue(…)` | **P2** mixed class args | none | receiver's closed type | not verifiable from fixture source (framework image); P2 | — |
| 10 | unitask | `System.Threading.Interlocked.CompareExchange<object>(…)` | canonical method arg, **canonical only** (no closed sibling) | none | none — the metadata table has no candidate | unknown; only the rgctx names it | — |
| 11 | unitask | `System.Runtime.CompilerServices.Unsafe.As<object>(…)` | canonical only | none | none | unknown | — |
| 12 | survivors | `UnityEngine.Animator.GetBehaviours<object>()` | canonical only | `where T : StateMachineBehaviour` | none (zero parameters) | unknown from the table | — |
| 13 | survivors | `LocalizedAsset<TObject>.LoadAssetAsync` family | canonical only (111 such defs) | — | none | unknown | — |
| 14 | survivors | `RGame…ActionStateNode.GetComponentInChildren/InParent` | canonical only | — | none | unknown | — |

Reading the table:

* **Sites 1, 3, 4 are provable now** (channels C1/C3 in §3) — 154 + 12 = 166 sites on
  these two trees, every one of them `where T : <class/interface>` so today's text is
  *not merely imprecise, it cannot compile*.
* **Site 2 is not provable from the call**: the callee takes no argument and the
  decompiled consumer (`tmpText1`) is typed `object`, so nothing in the decompiled text
  distinguishes the two instantiations the source uses in that one method. Only the
  hidden rgctx argument can settle it.
* **Site 5 is a mixed list**: one argument is proved, the others are not. Printing a half
  list is the failure mode the audit already warned about, so the rule must decline the
  whole list.
* **Sites 8–14 must keep `<object>`**: P2 spellings (8, 9) are not omissible, and
  10–14 are the 6 (unitask) / 111 (survivors) canonical-only definitions where the
  metadata table holds no candidate truth at all.

---

## 3. The rule (ranked)

### (a) PRINT the proved instantiation — first choice, in this order

**C1 — argument-position proof** (the audit's proposal). For a resolved generic callee,
when the declared parameter at position *k* is **exactly** the method's generic parameter
(VAR) or the class's (MVAR), the argument expression at *k* has a closed tracked type,
the type argument at that ordinal is canonical/unproved, and the callee is
unambiguously resolved (one MethodDef, no shared-body ambiguity), then
`method_args[ordinal] = that type`. The proof is *stronger* than `object` because it can
be checked against the constraint (§5). Covers sites 3, 4 and the
`Instantiate<T>(T, …)` / `Contains<T>(IEnumerable<T>, T)` / `ToList<T>(IEnumerable<T>)`
families. **All-or-nothing**: one unresolved ordinal declines the whole list.

**C2 — the call's own hidden instantiation argument** (the strongest channel, and the
one the lifter already reads for identity). When the call passes a method-info/rgctx
argument, resolve the MethodSpec it names; if exactly one closed spec is named and its
arity matches the declared generic arity, print those rows. This is the **only** channel
that can fix sites 2, 6, 10–14 (zero-argument callees and canonical-only definitions).
Open item: confirm the hidden argument is readable at the print site (§6.1).

**C3 — consumer-type narrowing, with a uniqueness gate**. When the callee's return type
is exactly its generic parameter and the call is the whole operand of a `return` (or the
whole RHS of a declaration), and exactly one closed sibling spec's argument equals the
consumer's declared type *and no other sibling's argument is a base/interface of it*,
print that sibling. Covers site 1's 154 sites: `GetOrAddComponent`'s MethodDef owns 78
specs with 78 distinct trigger arguments, so the return type of
`GetAsyncAwakeTrigger` (`AsyncAwakeTrigger`) names exactly one of them. The base-chain
check (`Il2Cpp.base_chain_tds`) is what keeps it sound: a consumer typed `Component`
must decline, because any `Component` subclass is also a valid source instantiation.

### (b) OMIT the list — deliberately narrow

Omission is only defensible where printing `object` is **provably an error**, i.e. where
the callee's own constraint rejects `object` (`where T : SomeClass/Interface`, `struct`;
`where T : class` and unconstrained parameters accept it), and where no channel proves
the instantiation, and where omission cannot change binding (the name + declared arity
resolves to exactly one generic member on the receiver's chain — otherwise C# could bind
a sibling overload silently).

Even then, omission trades `CS0311` for `CS0411` when inference has nothing to work with
(zero-argument callees). That is not a *compile* win; it is an honesty win, and it must
be counted, not assumed. **Do not adopt a blanket “omit when unproved”**: it would turn
the 154 `GetOrAddComponent` sites into `CS0411` on a callee where C1/C3 prove the answer,
and it would silently re-bind any generic method whose name has overloads.

### (c) KEEP `<object>` — the default

Everything not proved by C1/C2/C3 and not covered by (b): every P2 class-argument
position, every mixed list, every canonical-only definition, every callee whose
constraint accepts `object`. This is the decline-by-default half of the rule and it
covers 100% of today's text that the rule cannot improve.

**Ranked summary**: C2 ≻ C1 ≻ C3 ≻ (b, narrowly) ≻ (c). The evidence supports (a)
strongly (two of three channels need no new metadata decoding), and supports (b) only as
a last resort for the constrained residue.

---

## 4. Which sites would lose

The dangerous reading of “omit when unproved” is that some `object` in the tree is
*correct*. Measured:

* **Explicit `<object>` in the fixture sources: 0** — and in the stronger form, the
  literal `<object>` does not occur once in the 503 game/plugin source files (§0.4).
  No call site loses a spelling the source had.
* **Genuine `object` type arguments exist, but not in P1**: they live in P2 class-arg
  positions (`Dictionary<string, object>`, `Comparer<object>`, `IEnumerator<object>`,
  `ConditionalWeakTable<object, T>`, `Action<object>`) — 20 sites in the pinned UniTask
  image, 27 in survivors AC, and 5,690 / 917 lines mentioning a lowercase `object` type
  overall. Those belong to framework images whose source is *not* in the fixtures, so
  their genuineness cannot be source-witnessed here; the rule never touches P2, so none
  of them can be lost either way.
* **Inference-only spellings** (`t.SetTarget(target)` where C# infers `Tweener`) are not
  “lost” by printing the proved argument — printing it is the same type.

So under *this* rule the loss set is empty for every source-bearing image, and empty by
construction for P2. Under a blanket “omit”, the loss set is still zero *source*
spellings, but the risk set is not empty: every omitted list where the callee's name has
more than one generic declaration, and every zero-argument callee (`CS0411`). That is why
(b) is gated and why (a) is preferred.

---

## 5. Compile effect, per site class

Predicted from the metadata constraint (§0.5) plus the call shape. The gate for the
implementation is the survivors AC compile, where the audit already observed
`CS0311 ×5`, `CS0266`/`CS1503` fallout from `SetTarget<object>`'s changed result type,
and `CS8701 ×8` (quoted from the audit; the code is not characterised here).

| class | sites (this measurement) | today | after the rule | new errors |
|---|---|---|---|---|
| **C3-provable** (`GetOrAddComponent`, return-typed consumer) | 154 (unitask image) | `CS0311` (constraint `Component` rejected by `object`) — the emitted declaration proves it: `private static T GetOrAddComponent<T>(GameObject) where T : Component` | `GetOrAddComponent<AsyncAwakeTrigger>(gameObject)`, bound | **CS0311 → 0** on this class; result type now correct, so the `CS0266` family on those returns also clears |
| **C1-provable** (`SetTarget<T>(T,…)`, `OnComplete<T>(T,…)`) | 7 + 5 (survivors AC) | `CS0311` + `CS0266`/`CS1503` (the call's result widened to `object`) | proved argument printed; constraint satisfied | `CS0311 → 0`; `CS0266`/`CS1503` shrink; no new code |
| **C2-only** (`AddComponent<T>()`, `Array.Empty<T>()`, `GetBehaviours<T>()`, canonical-only defs) | 2 + the canonical-only population (6 unitask / 111 survivors **definitions**) | `CS0311` where constrained; **compiles but wrong type** where unconstrained (`Array.Empty<object>()`) | unchanged unless C2 lands | none (no text change). If (b) is applied to the constrained ones: `CS0311` → `CS0411` (1:1 swap, same site still red) |
| **mixed list** (`DOTween.To<Vector3, object, PathOptions>`) | 12 | mixed | unchanged (rule declines a half list) | none |
| **P2 class-arg** (`Dictionary<int, object>`, `Comparer<object>`, …) | 20 + 27 | correct or separately-owned | unchanged | none |
| **unconstrained provable** (`ToList<T>(IEnumerable<T>)`, `Contains<T>`) | 1 + 1 (+1) | `object` compiles, wrong element type → `CS1503` downstream | proved argument printed | upstream `CS1503` family shrinks; no new code |

**Where the change could introduce a NEW error**

1. **CS0411 (inference failure)** — omission on a zero-argument callee. Requires (b) not
   to be applied there; if it is, the site was already red (`CS0311`), but the message
   changes and the error count stays 1:1.
2. **Overload re-binding** — omission when the name has several generic declarations.
   Requires the binding-uniqueness gate in (b); C1/C3 print an explicit argument and
   cannot re-bind.
3. **A *wrong* proved argument** (worse than `object`): C1 must be all-or-nothing and
   must check the proved type against the constraint; C3 must pass the base-chain
   uniqueness gate; C2 must find exactly one spec.

**A discrepancy this task could not close**: the audit reports the UniTask image compiles
with only `CS8701 ×8`, yet the pinned build emits
`private static T GetOrAddComponent<T>(GameObject) where T : Component` **and** 154
`GetOrAddComponent<object>(…)` calls in the same class, which is `CS0311` by the C#
rules. Either that image's compile list was partial or the gate compiled a different
snapshot; the implementation must re-run `tools/gate.py compile` for the UniTask image
first and record the real CS0311 count before/after (§6.2).

---

## 6. Uncertainty register — what this document does **not** prove

1. **C2 reachability**: that the hidden instantiation argument's text is available at the
   point the call text is rendered. The mechanism is documented (`_tail_hidden_generic`,
   `calls.py:719-738`) and used for identity, but my probe for it at print time did not
   fire, so C2 is the *promising* channel, not a proved one. Land C1/C3 first; prove C2
   on the survivors `TMP_ExampleScript_01.Awake` site (mi 69712, which carries two of the
   five CS0311 witnesses and has no other evidence) before relying on it.
2. **The UniTask CS0311 discrepancy** in §5 — needs a real compile run, not reasoning.
3. **Mixed lists** (site 5, 12 survivors sites): the rule declines them, so 12 sites stay
   as they are; whether `TPlugin` is genuinely constrained is unverified.
4. **The `mixed` row class** (2,549 / 7,255 rows) mixes genuinely-`object` source
   arguments (`Dictionary<string, object>`) with canonicalised ones
   (`Dictionary<object, object>` for a shared `Dictionary<TKey, TValue>`). The metadata
   alone cannot separate them, which is exactly why the rule is gated on *proof* rather
   than on the row's shape.
5. **`__Il2CppFullySharedGenericType`**: fully-shared generics carry that type as an
   argument and print as `M<Unity.IL2CPP.Metadata.__Il2CppFullySharedGenericType>`, a
   *different* wrong spelling that is **not** counted in any `<object>` number here. It
   needs its own decision (probably the same omit/prove treatment) and is not covered by
   this rule.
6. **Exact tree revisions**: the unitask counts are HEAD-pinned (worktree `84d6569`,
   `out_unitask`); the survivors counts come from `out/survivors-roguelike-kit/r7_sf_new`
   (an earlier tree, 291 AC files). Re-run §0.3 on a fresh AC build before quoting 29.

---

## 7. Implementation sketch (for the round that owns `calls.py` / `types.py`)

`il2cpp/lifter/calls.py` and `il2cpp/runtime/types.py` are owned by other tasks right now,
so this is a sketch only.

1. **A placeholder predicate, shared by both seams.** Add one helper next to
   `_method_spec_type_args` (`types.py:683`): a spec's argument tuple is *proved* only if
   it is fully closed **and** not the canonical placeholder (`System.Object` in a shared
   slot). The discriminator is the one measured in §0.2: a canonical placeholder is a
   row whose argument is `System.Object` while the same MethodDef has closed sibling
   specs. Use it in `_hint_closed_type` (`values.py:456`) as well, so a placeholder can
   never be substituted into a declaration again.
2. **The printer declines instead of fabricating.** `generic_method_name`
   (`types.py:597`) gains an “unproved list” signal; `_info_name(('generic', si))`
   (`calls.py:123`) renders the bare name when the list is unproved *and* the (b) gates
   hold, else keeps today's `<…>` byte-identically.
3. **C1 in the proof seam.** Extend `_call_instantiation_args` (`calls.py:1044`) with the
   argument-position branch (parameter type is exactly VAR/MVAR at that ordinal, argument
   expression closed and not `_`/`default`/`null`), all-or-nothing across the list, and
   verify the proved type against the constraint before it is used.
4. **C3 with the base-chain gate**, reusing `_recv_member_ty`'s class-arg proof and
   `Il2Cpp.base_chain_tds` for the “no other sibling is a base of the consumer type” test.
5. **Constraints are already readable** — `Emitter._where_clause` /
   `meta.generic_param_constraints` — so the (b) gate needs no new metadata work.
6. **Gate**: probe-slice diff against a pin taken on the same tree, restricted to lines
   containing `<object>` or the affected names; then a survivors AC compile with
   `CS0311`/`CS0266`/`CS1503` measured before/after; then the unitask image compile.

Scratch instruments used for this document (kept under `%TEMP%\t36\`, not in the repo):
`census.py` (call-site + spec attribution), `probe.py`/`probe4.py` (per-call spec and
sibling truth), `probe3.py` (§0.2 scan), `probe5.py` (§0.5 constraints),
`analyze.py` (census report).

---

## Errata (round 8, after the change shipped as d0ed93e)

Two claims in this document are WRONG, found by the producer that implemented
the ranked rule and confirmed by the reviewer's census. They are corrected here
rather than silently edited, because the numbers were quoted onward.

1. **§0.4's "0 literal `<object>` in 503 source files" is false.** It holds for
   explicit `<object>` METHOD type arguments, and for the survivors fixture, but
   `fixtures/unitask/src` contains **352 literal `<object>` occurrences across
   214 files** -- mostly genuine `Action<object>` continuations -- plus 4
   `new X<object>(...)`. The claim that survives is the narrower one: no source
   call site passes `<object>` as a method type argument. Anything built on the
   broad form ("the source never writes `<object>`") is unsupported.

2. **§5's "the UniTask image compiles with only CS8701 x8" is false.** That gate
   used a ref closure too thin to type the generic constraints. With the
   fixture's own Managed closure plus the Unity engine references, the gate
   reports **156 CS0311 before the change** and 2 after (both a different
   defect: `GetAwaiter<T>` with a wrong closed argument). The lesson generalizes
   past this document: **a diagnostic count is only comparable when the ref
   closure is stated**, and a closure that omits the assemblies which declare a
   constraint silently converts a hard error into no error at all. Every compile
   number in this repository should name its compiler, its ref closure, and the
   image set.
