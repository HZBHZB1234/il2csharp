# The Il2CppClass member spelling class — census, source question, decision

Round 8 investigation (task t69). Answer: **no spelling recovery exists for
`typeof(X).initialized` / `typeof(X).typeHierarchyDepth`; keep the spelling.**
Those sites are not mis-resolved static-field accesses — they are reads of
IL2CPP's own class structure, emitted from a fixed offset table, and the source
C# at those sites contains no member at all. The recoverable subclass is a
*structural* one (the AOT class-init guard), it lives in `il2cpp/dec/sugar.py`,
and this document quantifies it and hands it to round 9 with the predicate
spelled out. Nothing in `il2cpp/` changed.

---

## 0. The decision in one paragraph

The emitted `typeof(X).initialized` is produced by `Lifter._klass_member(disp)`
— an **offset → name** table for the v31 `Il2CppClass` layout
(`il2cpp/lifter/values.py:1797`), consulted only when a value of kind `klass`
(a `typeof(...)` usage slot or a `x.getClass()`) is dereferenced at a fixed
displacement (`values.py:863-880`). A static-field access is a *different
instruction chain*: it reads the class's `static_fields` blob
(`KLASS_STATIC_FIELDS` = 0xB8) and is already spelled `X.field` by
`_spell_static_fields` wherever the row proves. The two are separable by
identity — the offset, not the spelling — and the class in question only ever
contains the second kind of read: `0xE4` (class-init flag) and `0x130`
(type-hierarchy depth). Neither has a source member, so there is nothing to
fold, and a rewrite keyed on the member name would fabricate one.

---

## 1. Census

### 1.1 Trees named

| tree | what it is | files | lines | klass sites |
|---|---|---|---|---|
| `out/unitask/cw14` | built tree, UniTask fixture | 466 `.cs` | 87,721 | **30** |
| `out/survivors-roguelike-kit/cw13s` | built tree, Survivors fixture | 291 `.cs` | 41,423 | **8** |
| current HEAD, in-process | `Assembly-CSharp` image, both fixtures | — | — | unitask AC **0** in 257 lifted methods (all its sites live in the `UniTask` image); survivors AC **6** in the two carrier methods, i.e. the same sites the tree shows |
| archived `limbus`, in-process | bound sample, MethodDefs `[0,40)` | — | — | 1 site in 35 liftable methods, 0 crashes |
| the record | Limbus 6,000-method prefix (round 7) | — | — | 3,945 (not re-measured; see §1.5) |

The two built trees are *older* builds than HEAD (they predate round 8's
store/instantiation work), which is why the current-HEAD in-process column
exists: the klass class is small enough to check both ways, and the two
survivors carriers reproduce the tree's shapes at HEAD, with the bodies
hashable for a later before/after —
`FileManager.WriteToFile` `0x1803E7F10` 26 lines, 1 site,
`sha256 60ca89c4acb772afa1752eed4e58c9abc39d630499897bcc183fd8d6675bed7b`;
`TMP_TextEventHandler.LateUpdate` `0x1803BAA00` 147 lines, 5 sites,
`sha256 efd34eedc1bdbd78dc1f3c2e6707548e18c8cfdaddd674b138aab34299fe1576`.
The Limbus number is the round-7 record and is deliberately not re-measured —
in-process lifting runs ~38 s per Limbus method, and the task's own rule forbids
a full export for a figure already in the record.

### 1.2 By member name

Only **two** of the thirteen names in the producer's vocabulary reach output on
these fixtures; the other eleven (`static_fields`, `name`, `namespace`,
`typeHierarchy`, `element_class`, `parent`, `byval_arg`, `this_arg`,
`instance_size`, `natural_size`, `cast_class`) are unreached (the static-fields
one is consumed earlier by the blob spelling, the rest are not on any recovered
path).

| member | unitask | survivors | offset | meaning in `Il2CppClass` |
|---|---|---|---|---|
| `typeHierarchyDepth` | 30 | 0 | `0x130` | depth byte the runtime's IsInst indexes with |
| `initialized` | 0 | 8 | `0xE4` | the one-time class-init flag |

### 1.3 By access shape

| shape | unitask | survivors |
|---|---|---|
| `typeof(X).m` | 30 | 8 |
| `Type.GetTypeFromHandle(...).m` | 0 | 0 |
| indirect receiver (`(...Il2CppClass...).m`) | 0 | 0 |
| `x = typeof(X).getClass()`-rooted receiver | 2 of the 30 | 0 |
| **store-shaped** (`typeof(X).m = v`) | **0** | **0** |

Every site is a plain `typeof(X).<member>` read (2 of the 30 unitask sites read
the depth through a `getClass()` receiver: `obj30.getClass().typeHierarchyDepth`).
The store shape does not exist in either tree, which matters for §4.3: the
`write=True` leg of `_sf_proof` drops the read-only deny clause, and that
freedom is simply unreachable for this class.

### 1.4 By image and by shape family

| image | klass sites |
|---|---|
| `UniTask` | 27 |
| `UniTask.TextMeshPro` | 3 |
| `Assembly-CSharp` (survivors) | 8 |

| member / shape | count | example |
|---|---|---|
| `typeHierarchyDepth` / depth comparison | 14 | `if (((byte*)obj1 + 0x130)[0] >= typeof(T).typeHierarchyDepth)` |
| `typeHierarchyDepth` / hierarchy probe | 14 | `if (((byte*)((byte*)obj7 + 0xc8)[0] + typeof(T).typeHierarchyDepth*8 - 0x8)[0] == typeof(OperationCanceledException))` |
| `typeHierarchyDepth` / value copy | 1 | `obj18 = typeof(AsyncOperation).typeHierarchyDepth;` |
| `typeHierarchyDepth` / other | 1 | `if (ex.getClass().typeHierarchyDepth < typeof(T).typeHierarchyDepth)` |
| `initialized` / guard head | 8 | `if (typeof(Debug).initialized != 0)` |

8 unitask files and 2 survivors files carry the class
(`UniTaskValueTaskExtensions.cs` 8, `UniTask.cs` 6, `MoveNextSource.cs` 4,
`UnityAsyncExtensions.cs` 4; `TMP_TextEventHandler.cs` 5,
`FileManager.cs` 3).

### 1.5 The neighbouring class, for contrast

The census counted **every** `typeof(<T>).<member>` site, not just the klass
ones, because the contrast is the argument. Note what a tree can and cannot
measure: `_spell_static_fields` rewrites the sites it proves, so those sites no
longer contain `typeof(` at all and are invisible here. What remains in a built
tree is exactly the **declined** population, and it splits three ways:

| site kind | unitask | survivors |
|---|---|---|
| `typeof(X).__static_fields + N` (blob offset, unproved) | 76 | 9 |
| `typeof(X).<real static field>` (member form, declined) | 16 | 0 |
| **klass members** (this task) | **30** | **8** |
| **total remaining `typeof`-rooted member reads** | **122** | **17** |

The 16 unitask member-form survivors are `gate` (11), `pool` (2), `listPool` (1),
`__field_UnobservedTaskException` (2) — *real* fields the pass declined for
positional reasons (a following `.`, i.e. a call receiver such as
`typeof(UniTaskSynchronizationContext).gate.Enter(...)`), a separate and
spelling-recoverable class that this task does not touch (§4.4). The point the
table makes for *this* task is that the klass class is not the whole spelling
problem even on the small fixtures, and that the two neighbours are genuine
field reads while it is not.

---

## 2. The source question, answered from the binary

The question: at these sites, what does the original C# contain? The answer is
in the native code, and it is the same answer on both fixtures.

### 2.1 `initialized` is the runtime's class-init guard

`Assembly-CSharp` `RGame.RoguelikeKit.FileManager.WriteToFile` (`0x1803E7F10`),
instruction window around the class read:

```
0x1803E7F4D  mov  rcx,[1829F9638h]      ; the cached Il2CppClass* of Debug
0x1803E7F54  cmp  dword ptr [rcx+0E4h],0 ; klass->initialized
0x1803E7F5B  jne  short 1803E7F62h        ; already initialized -> skip
0x1803E7F5D  call 00000001802E13B0h       ; il2cpp_runtime_class_init(klass)
0x1803E7F62  xor  ecx,ecx
0x1803E7F64  call 0000000181D2A830h       ; Debug.LogError(...)
```

That is the compiler's own bookkeeping: *ensure the type's static constructor
has run before touching a static member of it*. The source contains only the
guarded statement (`Debug.LogError(...)`), never a read of a member called
`initialized`. The emitted shape confirms it textually — the guard's two arms
carry the **same** statement:

* `FileManager.cs:28,63,106`: `if (typeof(Debug).initialized != 0) { A } else { B }`
  with `A` and `B` identical (both `Debug.LogError(text4); flag1 = false;`);
* `TMP_TextEventHandler.cs:153,162,196,219,270`:
  `if (typeof(TMP_TextUtilities).initialized == 0) { real1 = vector31.x; }`
  where the guarded assignment repeats the value already assigned on the
  preceding line.

Both are the CFG's duplication of the code that follows the init call, i.e. a
degenerate guard. There is no source static member to recover: the "member" is
a runtime flag, and the statement the source wrote is the one *inside* the
guard.

### 2.2 `typeHierarchyDepth` is the inlined IsInst fast path

`UniTask` `Cysharp.Threading.Tasks.MoveNextSource.GetStatus` (`0x180F44180`):

```
0x180F44229  mov   rdx,[1818D97F8h]      ; cached Il2CppClass* of
                                         ;   OperationCanceledException
0x180F44230  mov   rax,[rax]             ; receiver's klass
0x180F44233  movzx ecx,byte ptr [rdx+130h]  ; target->typeHierarchyDepth
0x180F4423A  cmp   [rax+130h],cl            ; source->depth < target's?
0x180F44240  jb    short 180F44265h         ; shallower -> not an instance
0x180F44242  mov   rax,[rax+0C8h]           ; source->typeHierarchy
0x180F44249  cmp   [rax+rcx*8-8],rdx        ; hierarchy[depth-1] == target?
0x180F4424E  jne   short 180F44265h         ; no -> not an instance
```

This is the runtime's exact `IsInst`/cast skeleton, and the source at that site
is an `is`/`as` expression (`obj is OperationCanceledException`, a cast in
`GetStatus`). The depth compare and the hierarchy probe are two halves of one
machine-level test; the emitted C# splits them into two statements because the
diamond was not folded back into the cast.

### 2.3 What would make this answer stronger, and why it was not needed

The decisive external check is a diff against the real source of the two
libraries (UniTask is public; the Survivors code is not, but its shape is
`Debug.LogError` in a `catch`, visible in the emitted body). It was not run
because the emitted and native evidence already decide the question in a way a
source diff cannot improve on: an arm that is *byte-identical* to the other arm
can never depend on the condition, and `_klass_member` is keyed on the offset,
not on anything the source could have written. If a future round wants the
cross-check anyway, the three files to diff are `FileManager.cs` (survivors),
`TMP_TextEventHandler.cs` (survivors) and `MoveNextSource.cs` / `UniTask.cs`
(unitask) at the line numbers in §1.4.

---

## 3. Classification: every site is a runtime read, none is a missed field

The task's premise was that these are *"residuals of static-field accesses that
were resolved to a raw class-structure read instead of to the source's static
member"*. The census falsifies that for this class, and the argument is
mechanical, not statistical:

1. **Different instruction.** A static-field access reads
   `klass->static_fields + N` (`KLASS_STATIC_FIELDS` = `0xB8`). The klass class
   reads `0xE4` / `0x130` — the header. The producer is a separate branch
   (`values.py:865` for the blob, `values.py:875` for the vocabulary), so a site
   is one or the other by construction, and only the blob branch feeds
   `_spell_static_fields` (76 + 9 sites still declined in the trees, §1.5 — the
   ones it proves are spelled and no longer visible).
2. **Different owner.** `typeof(X).initialized` names the class of `X`; a
   static field of `X` lives in `X`'s own blob. `X.initialized` (a real field)
   and `typeof(X).initialized` (the header flag) are different addresses on
   every binary, and the metadata proves the difference: `static_off_path`
   resolves the blob offset, and no static FieldDef in any of the three
   fixtures is named after a klass member at all —
   `initialized` appears as an **instance** field 2× (unitask, `AsyncLazy<T>`),
   6× (survivors), 17× (limbus); `name` 25×/95×/182×; `parent` 19×/15×/45×.
   Those are ordinary source names, and the identity rule must not fold them
   into a klass read — nor the reverse.
3. **Different source statement.** §2 shows the source at an `initialized` site
   is the guarded statement, and at a `typeHierarchyDepth` site it is an
   `is`/`as`. Neither is a field access.

There is therefore no subclass in which "the access came from a metadata CLIENT
field the printer missed". The class splits into two *runtime* statements, and
both are recoverable only by folding structure, not by respelling:

| subclass | sites (unitask/survivors) | source form | recovery |
|---|---|---|---|
| class-init guard, degenerate (3 arms-identical + 5 redundant body) | 0 / 8 | the guarded statement | elide the guard (`sugar.py`) |
| IsInst depth/hierarchy diamond | 28 / 0 | `x is T` / `(T)x` | fold the diamond (`sugar.py`/`structure.py`) |
| depth value copy | 1 / 0 | none (a register save inside the same diamond) | falls out of the diamond fold |
| other (`getClass()` receiver) | 1 / 0 | as the diamond | same |

---

## 4. Recommendation and cost

### 4.1 R1 — keep the spelling (this is the decision for `textpass.py`)

No rewrite, and specifically **no predicate keyed on the member name**. The
spelling is the faithful rendering of what the instruction does: a read of a
runtime field through a `typeof` value. If a future round wants the emitted C#
to *compile*, the honest options are the structural folds below — removing the
statement that mentions the runtime at all — never renaming its member.

Cost of doing nothing: the class contributes `CS0117`/`CS1061` rows for the
images that carry it. On the two small fixtures that is 38 lines out of ~129k,
i.e. 0.03 % of emitted lines; on Limbus the round-7 record puts it at 3,945
sites on a 6,000-method prefix. On the small fixtures it is not even the
largest *spelling* residual — the declined blob form is 76 + 9 sites (§1.5) —
but those are real fields with a proof path, while this class has none.

### 4.2 R2 — the real recovery is `_class_init_strip`, and it is out of this task's scope

`il2cpp/dec/sugar.py::_class_init_strip` already recognizes
`if (k.initialized == 0) { il2cpp_runtime_class_init(k); }` and drops it. It
declines on exactly two things (`sugar.py:616-639`):

1. an `else` follows the guard (`lines[j+1].strip() != 'else'`), and
2. the guarded body is not the class-init call (`_CLSINIT_BODY_RX`).

The residual sites are precisely those declines, and each has a witness:

* **class 1, identical arms** (survivors 3 sites, all in
  `RGame.RoguelikeKit.FileManager` — `WriteToFile` `0x1803E7F10`,
  `ReadFromFile` and `MoveFile`; source lines 28, 63, 106):

  ```
  if (typeof(Debug).initialized != 0)
  {
      Debug.LogError(text4);
      flag1 = false;
  }
  else
  {
      Debug.LogError(text4);
      flag1 = false;
  }
  ```

  `A` and `B` are byte-identical after stripping indentation, so the condition
  is observationally irrelevant and the two arms collapse to one — the source
  statement, exactly as §2.1 says. Predicate: the guard head matches the
  existing `_CLSINIT_IF_RX`/`_CLSINIT_IF2_RX`; the `else` arm's body equals the
  then arm's body line for line; and the compared token is a member from the
  *offset* vocabulary rather than a name the metadata declares as a static field
  of the spelled type. That last clause is what keeps this identity-based: a
  real static field named `initialized` must not be treated as a guard.
  Cost: `sugar.py` only, ~30 lines, decline-by-default. Population: 3 on
  survivors; unmeasured on Limbus, where the guard shape dominates (round 7's
  build notes count `typeof(X).initialized == 0` at 19,646 tree-wide after
  fix 134), so a measured split of "degenerate" vs "real class-init body" is
  the first thing round 9 should produce there.
* **class 2, redundant body** (survivors 5 sites, all in
  `TMPro.TMP_TextEventHandler.LateUpdate` `0x1803BAA00`, source lines 153, 162,
  196, 219, 270):

  ```
  float real1 = vector31.x;
  if (typeof(TMP_TextUtilities).initialized == 0)
  {
      real1 = vector31.x;
  }
  ```

  The guarded body re-does the value the preceding statement just produced.
  Predicate: the body is exactly one assignment `x = V`; the immediately
  preceding statement is `T x = V;` (or `x = V;`) with a byte-identical `V`;
  `x` is a local with no intervening use; and the guard head passes the same
  identity clause as class 1. Cost: same file, similar size — and the ordering
  obligation is the whole risk, so only a *literal or already-loaded* `V`
  qualifies.

Both are `il2cpp/dec/sugar.py` changes: **the recovery needs `dec/`, not
`textpass.py`**, so per the task's scope rule this document stops here and
hands the item to round 9 with the predicates and witnesses above.

### 4.3 R3 — the IsInst diamond (`typeHierarchyDepth`)

Folding `depth compare + hierarchy probe` back into `x is T` is a structural
fold in `dec/sugar.py`/`dec/structure.py` on the two-statement skeleton of §2.2.
It is a bigger change than R2 (the receiver and target klass must both be
proved, and the *result consumer* must be a boolean branch), it changes 30
unitask sites, and it is the natural round-9/10 follow-up once R2 lands. Not
attempted here.

### 4.4 The one textpass-recoverable neighbour (not this class)

The 16 unitask member-form survivors (`gate`, `pool`, `listPool`,
`__field_UnobservedTaskException`) are *real* static fields, declined at
`textpass.py:1546` because a `.` follows the member (a call receiver:
`typeof(X).gate.Enter(ref flag1)`). They are identity-provable already
(`_static_field_row` finds the row); the decline is positional. That is a
separate task with its own proof obligation (the address-hop guard exists for a
reason), and it is not part of the klass-member decision.

### 4.5 What must not be done

* a rename keyed on the member spelling (`initialized` is a plausible real
  field name, §3.2 — three fixtures carry 25 instance fields named `initialized`
  between them);
* dropping the line, or replacing it with a comment: a guard's arm is real code,
  and a comment would not preserve it;
* mapping `typeof(X).initialized` to `X.initialized`: that *is* the fabricated
  member the class is being blamed for;
* relaxing `_sf_proof`'s deny clause to "keep" the class: the clause is what
  stops the spill from being read as a field, and it is identity-safe because
  the blob form bypasses it (§3.2).

---

## 5. What this task changed

Nothing in `il2cpp/`: the investigation produced a decision, not a code change,
because no proof of a source member exists (§3). The decision is pinned by
`tests/test_r8_klass_member.py`:

* `test_the_klass_vocabulary_is_the_class_layout_not_a_name_list` — the
  producer is offset-keyed (`0xE4 -> initialized`, `0x130 -> typeHierarchyDepth`,
  unknown offsets stay hex), so the spelling is a layout fact;
* `test_a_klass_member_read_is_never_spelled_even_when_a_field_has_that_name` —
  a type that really declares `static int initialized;` still does not capture
  the klass read (per member, with rows and without);
* `test_the_blob_form_still_spells_a_real_field_named_after_a_klass_member` —
  the other half of identity: the same field reached through the blob offset is
  spelled, so the deny is not a blanket name ban;
* `test_the_store_form_is_a_different_claim_and_the_lifter_never_emits_one` —
  the write leg drops the deny clause by design, and no store-shaped klass site
  exists in either tree, so the freedom is unreachable;
* `test_an_unproved_population_is_byte_identical` — everything unproved passes
  through unchanged;
* `test_every_klass_member_line_in_a_real_body_is_left_byte_identical` (game,
  archived `limbus`) — over a 400-method prefix, re-running the spelling pass
  over every finished body that carries a klass member changes nothing.

## 6. Reproduction

The census and the native windows are reproducible from three scripts (not
committed; `%TEMP%/t69/`): `census.py` (every `typeof(...).member` site, by
member/shape/image), `klass_shapes.py` (the klass class by shape family, and
the store-shaped count) and `native3.py` (the two native windows in §2, by
lifting the named VAs in-process). `ac_census.py` does the same census
in-process at the current HEAD for the `Assembly-CSharp` image of both small
fixtures. All of them read fixtures through `fixtures.resolve` +
`corpus_common.load`, i.e. the same path the gates use; none writes a tree.
