# Artifact fix report — fixes 198/199/200 (2026-11-13)

Three classes of decompiler artifact were traced to their root causes and
fixed in the lifter/decoder. Every fix is decline-by-default: a site that
does not meet the exact proof keeps today's output byte-for-byte.

Measured against the live Limbus build (`limbus-live`, metadata v39),
Assembly-CSharp only, 25,318 files. Baseline = `out/limbus-live/live20261112`
before the fixes; after = the rebuild with all three landed.

## What was wrong and why it mattered

| class | sites before | after | what a reader saw |
|---|---|---|---|
| `float2_nan` | 478 | 45 | `(float2)(float.NaN, float.NaN)` where the machine did `Mathf.Abs` |
| `out_arg_amp` | 1,482 | 3 | `d.TryGetValue(k, &x)` – a raw `&`, not `out x` |
| `out_arg_dropped_return` | 79 | 0 | `GetData` looked like it always returned null |
| `data_placeholder` | 50,399 | 50,047 | class-init flag never resolved |
| `ret_shift_bool` | 332 | 302 | `return num1 >> 8;` – a 16-bit bool spill read as `1 >> 8` == 0 |
| `ret_shift_32` | 239 | 217 | `x >> 32 == idx` – the second field of a packed ValueTuple |

Truly-empty bare `data_` guards (the ones fix 200/200b targets) went
**350 → 1**; total bare `data_` guard lines 22,883 → 22,521 (−362, the
remainder are guards with real bodies, correctly declined).

The `out_arg_dropped_return` family is the one that actively misleads: a
public lookup API appears broken. It is now zero on this image.

Structural gates are unchanged (goto/1k 4.98 vs 4.99, structured 21.54 vs
21.46, undef 0.251 vs 0.251, avg_lines 201.4 vs 201.8); brace 0 unbalanced;
parse 0 bad / 0 error / 0 recovery nodes. Build: 25,320 files / 178,033
bodies / 0 failed / 0 fallbacks / 0 emit failures, exit 0, no MemoryError.
Portable suite: 5,931 passed / 0 failed. Game goldens: 64 skipped (no
in-tree body snapshots), byref game tests pass.

Ground truth re-verified in the BUILT tree (not an in-memory lift):

    GetData        : var x = default; this._dict.TryGetValue(id, out x); return x;
    IsGroupMember  : bool flag1 = ...IsCompanionPersonality(id); return flag1;
    <RemoveTargetIdx>b__0 : if (x.Item1 == this.characterid) return x.Item2 == this.idx;
    AbilityEffect_AnimationLevelByState : 0 NaN-pairs, 8 Mathf.Abs

## Fix 198 — narrow-width and packed aggregate extraction

`il2cpp/lifter/aggregates.py` (`_packed_subfield`), `il2cpp/lifter/insn.py`.

- **A-1 16-bit bool spill.** MSVC stores a bool in the HIGH byte of a stack
  word, a constant in the low byte, reads the word and shifts
  (`mov [rsp+41h],al; mov byte [rsp+40h],1; movzx eax,word; shr ax,8`). The
  high-byte tile must compose into the `!mem:` word so the shift resolves to
  it. Ground truth: `IsGroupMember` mi=119800 → `return flag1;`.
- **A-2 packed value type.** `shr rdx,20h` on a `ValueTuple<int,int>` passed
  in one register is `.Item2`. Ground truth: `<RemoveTargetIdx>b__0`
  mi=107513 → `if (x.Item1 == this.characterid) { return x.Item2 == this.idx; }`.
- **A-3 abs mask.** The 16 bytes at 0x188922050 are `0x7FFFFFFF` ×4 – a
  sign-clear mask, i.e. `Mathf.Abs`, not a NaN pair. Ground truth:
  `AbilityEffect_AnimationLevelByState.Update` mi=35258.

Decline decisions (each keeps old output):
1. A-1 fires only for an exact 16-bit word (width 2, 1-byte read, offset 0/1);
   a wider composite (the 16-byte Length tile) declines.
2. A-2 only closed GENERIC value types (type_enum 0x15) with a proved closed
   key and proved layout; non-generic structs, byref, unclosed generics decline.
3. A-2 nested member path (a `.` in the resolved name) declines.
4. A-2 member whose declared size ≠ the read width declines.
5. A-2 whole-width / out-of-range sub-read declines.
6. A-3 only when the 16 bytes are exactly four `0x7FFFFFFF` words; a real
   quiet-NaN, a short read, or any other mask declines.
7. A-3 only ANDPS with a text-bearing register LHS and a memory RHS carrying
   `_bytes` provenance; missing bytes declines.
8. SHR only byte-aligned shifts (shift % 8 == 0) on a 2/4/8-byte register;
   non-byte shifts, SAR and variable counts decline.
9. CMP fold only when the other operand is a real memory field read; a
   register-vs-register comparison keeps today's text.

## Fix 199 — out/ref argument pipeline

`il2cpp/lifter/values.py`, `calls.py`, `runtime/fields.py`, `expr.py`.

The original diagnosis (a slot-mapping bug) was **wrong**, and measuring
proved it: the `&s_30` argument IS matched to the right parameter. The real
defect is that `_class_type_subst` replaces a parameter's whole Il2CppType
tuple with the call's closed class argument, so `out TValue` `(1216,
0x20130002)` became `(22770, 0x120000)` – byref bit 29 and the `Out`
ParamAttributes both gone, and every consumer asked the *substituted* type.

- **B-1** `_param_abi_keep` (expr.py) re-attaches the DECLARED row's byref
  bit and ParamAttributes; substitution now supplies type identity only.
- **B-2** `_kill_byref_slots` computes the write width through the new
  `_sf_field_size_closed` (fields.py), which resolves a VAR/MVAR pointee
  through a provable closed instantiation. `_sf_field_size` itself is
  byte-identical (still 2-positional, ~30 call sites).

A regression was found and reverted during development: an "unknown width →
invalidate a pointer-sized cell" fallback duplicated side effects
(`bool f = d.TryGetValue(k, out x); if (!(d.TryGetValue(k, out x)))`, mi 19/20)
because the extra `!mem:` fact made the post-call reload materialize a second
copy of the call. The shipped rule stores **only when the width is provable**.

Decline decisions:
- `_param_abi_keep` declines when the declaration has no ABI facts (mask 0),
  is not a tuple, or the substitution is identity.
- A by-value parameter with a raw `&` keeps the raw `&` (never invents `ref`).
- OPEN GENERIC width: no provable instantiation → no store (old behavior).
  The MODIFIER still renders `out`/`ref` – byref-ness and ParamAttributes are
  declaration facts provable with no instantiation.
- MVAR pointee: class args cannot bind a method param → decline.
- >1 shared-body candidate: untouched. Neither function is reachable for an
  unresolved shared body; that path returns earlier, so those sites keep
  today's spelling byte-for-byte.
- `_sf_field_size` signature and every answer unchanged.

## Fix 200 — class-init guard shells rendered as `data_NNN`

`il2cpp/dec/build.py` (`_EMPTY_INIT_GUARD_RXS`).

The runtime class-init guard already drops for its `typeof(X).initialized == 0`
and `((byte*)typeof(X)+0xe0)[0]` spellings (24,846 sites). The `data_NNN`
spelling was the gap: the flag load was never resolved to a class pointer.
Added the exact empty-guard pattern `if (data_X != 0) { }` (no `else`).

**Fix 200b — pass ordering.** `drop_empty_init_guards` runs BEFORE the two
card-marker passes, but a class-init guard's body is very often ONLY Boehm
write-barrier residue (`while ((typeof(X)._f & 8589930496) >> 12 & 63 != 0)
{ }` plus card-index fragment lines). Those lines are still present when the
guard pass runs, so the guard is non-empty then and empty only afterwards.
The fix re-runs the SAME pass after `drop_dead_cardmark_fragments`; it is
idempotent, and it can only drop a guard whose body the earlier lines just
proved is empty. This is a second call, not a reorder – a reorder would change
output for methods the current order deliberately shuffles.

Decline decisions (each keeps old output):
- Any guard with a non-empty body that is not pure card-marker residue.
- Any guard with an `else`.
- Other `data_NNN` placeholders (1,883 distinct addresses exist in the tree;
  only the class-init flag family is touched).

**NOT fixed in 200, and deliberately out of scope:** the 8 surviving
`do { ... } while (data_X == 0);` sites (CharacterState, FAQ_Tab,
SinActionModel, 3× RailwayDungeon, RailwayDungeonSelectBuffPopup). These are
NOT class-init guards. Disassembly (e.g. `CharacterState.SetModel` VA
0x1814EC090) shows `cmp dword [1895718C8h],0 / je` followed by the Boehm
card-mark sequence `shr 0Ch / and 3Fh / bts / lock cmpxchg / jne` – the
condition IS the GC-enabled flag and the loop body carries real stores. That
is a write-barrier retry loop mis-modelled as a `do-while` back-edge. Fixing
it correctly requires recognising the `lock cmpxchg` card-mark sequence in the
LIFTER and emitting a single conditional store, which is a separate and larger
piece of work than a text pass can prove. Leaving the 8 sites is the honest
choice; deleting the condition would silently drop a real write barrier.

## How the numbers above were produced

- Baseline census: `tools/artifact_census.py --tree out/limbus-live/live20261112
  --only Assembly-CSharp,Assembly-CSharp-firstpass` → `artifact_census_live20261112_AC.json`.
- After census: same tool on `out/limbus-live/final198_200`.
- Comparison: `tools/artifact_census.py --compare before.json after.json`
  (per-1k-file normalised so a tree-size change cannot masquerade as a win).
- Gate reports: `validation_reports/final198_200.{brace,parse,quality}.json`.

## Build reliability note

The first full Assembly-CSharp rebuild ran with `--workers 6` and produced one
`MemoryError` on TypeDef 2220 `BuffDetail` (a 356-method type). The failure
killed the whole type-range task of that worker: 198 consecutive type files
(2223–2547) went missing, plus BuffDetail itself. A standalone single-worker
rebuild of BuffDetail succeeded (487 bodies, 0 failed), proving the error was
transient memory pressure, not a defect — the box had ~11 GB free but six
lifter processes each holding a large type can spike past it. The final
rebuild therefore ran `--workers 4` and completed with 0 failed and exactly
25,318 files (identical to the pre-fix tree's count). Use `--workers 4` for
this build; `--workers 6` is not safe on a 31.5 GB box with other processes up.

The `m_cachedptr +136` / `vtable_slot +3` seen between the two trees are
ordinary rendering churn, not regressions: a single changed condition in a
method with a long `m_CachedPtr` chain re-renders the whole chain, and
`vtable_slot` sites shift when an enclosing expression is re-lifted. Neither
pattern is produced by the three fixes (they touch no pointer/Unity-ABI path).
Both are far below a per-1k change of 0.4 %.
