# AGENTS.md — new-session tutorial

`il2csharp` is an IL2CPP → C# decompiler: `global-metadata.dat` +
`GameAssembly.dll` in, a C# tree out, every body lifted from native x64.
This file orients a new session. Normative rules live in `CLAUDE.md`;
start there, then `docs/todo.md` (Current work section).

## First reads (in order)

1. `CLAUDE.md` — architecture, mandatory guardrails, validation gates.
2. `docs/todo.md` — current work (top section is live), what's done,
   what's deferred with evidence.
3. `docs/` set — the live reference and the `§NN`-owning archives (index:
   `docs/README.md`). Per-round plans, handoffs and the old todo ledger were
   local-only history and are no longer in the repository (2026-12-01).
4. `docs/README.md` — map of every doc and `§NN` cross-reference.
5. `docs/construct-mapping.md` — what native constructs recover as what
   C#, plus the detailed internals/validation notes.

## Code map

- `il2csharp.py` — thin CLI launcher (frozen CRLF **with** BOM; the only
  CRLF file).
- `il2cpp/` — the package (all LF, no BOM). Public names re-exported
  from `il2cpp/__init__.py`:
  - `metadata.py`, `binary.py` — `global-metadata.dat`, PE/ELF frontends.
  - `runtime/` — `Il2Cpp`: registrations, usage slots, EH4 (`core.py`
    holds the class; `registration`/`types`/`fields`/`eh` mixins).
  - `lifter/` — symbolic x64 over iced-x86 (`state`, `values`, `insn`,
    `calls`, `render` mixins; `aggregates.py` = stack-tile/struct
    provenance).
  - `expr.py` — `Expr` values (text + il2cpp type tuple + kind).
  - `dec/` — CFG + structured decompiler: `build` (blocks, site scans),
    `analyze` (dry/real exec, merges, phi copies), `structure`
    (the ~25-stage statement pipeline — pass order matters, read it
    before reordering), `flow`/`highlevel` (sugar passes incl.
    `_switch_synth`, `_hash_string_switch`), `textpass` (final
    `*(E+N)` → `((byte*)E+N)[0]` rendering), `emit`, others.
  - `emitter.py`, `headers.py`, `cli.py`, `arm64.py` scaffold.
- `tests/` — portable unit tests (LF) + game goldens
  (`test_game_goldens.py`, `tests/goldens_review84.json` — frozen).
- `tools/` — `inspect_methods.py` (`--mi` exact MethodDef rows),
  `corpus_common.py` (fixture loader), `fixtures.py` (fixture registry —
  **the only place a game path is resolved**), `gate.py` (all gates),
  `gates/` (`tree_brace_audit.py`, `compare_trees.py`), `promote.py`.
  Add `tools/` to `PYTHONPATH`.
- `fixtures/` — **local-only** game fixtures (`fixtures/registry.json` +
  `fixtures/<id>/game/`, git-ignored). See `docs/fixtures.md`. A fresh
  clone has only the tracked `fixtures/registry.example.json`.
- `out/` — **local-only** build trees (`out/<id>/<label>/`, git-ignored).
  Replaces the old `final_out/` / `*_out1/` naming for new work.
- `validation_reports/` — **local-only** gate evidence, untracked since the
  2026-12-01 history rewrite: gate reports and the quality baseline are
  regenerated with `tools/gate.py` / `tools/quality_gate.py --record` (see
  `docs/regenerating-reports.md`). Frozen per-round scout evidence is not
  reproducible; 38 test modules skip their collection when the tree is
  absent.

## Session setup (PowerShell or Git Bash)

```powershell
$env:PYTHONHASHSEED = '0'
# Preferred: register the game once in fixtures/registry.json, then:
python tools/fixtures.py doctor --id limbus
# Legacy override still works:
#   $env:IL2CSHARP_METADATA = '...global-metadata.dat'
#   $env:IL2CSHARP_BINARY   = '...GameAssembly.dll'
$env:PYTHONPATH = '<repo>;tools'
```

Git Bash equivalent: `export PYTHONHASHSEED=0` and
`export PYTHONPATH='<repo>;tools'` — the path separator stays `;` on
Windows.

## Common tasks

**Lift one method** (the fast loop — no file I/O):
`tools/inspect_methods.py --metadata ... --binary ... --mi 25293`.
Goldens key on MethodDef row (`mi`), never VA (shared bodies alias).

**Portable tests:** `python -m pytest -q -m "not game" --disable-warnings`
(no game needed). **Limbus tests:** `python -m pytest -q --game limbus`
(optional `--strict-games` to fail on a missing or mismatched archived
fixture). **Full suite:** `python -m pytest -q` — game-marked tests skip
cleanly when their fixture is absent, so a fresh clone is pass+skip, never
fail. The older sample-game tests are marked `shiftatmidnight`; the archived
Limbus fixture is `limbus` (see `docs/fixtures.md`).

**Rebuild a tree:** `python il2csharp.py --fixture <id> --label <name>
[--only Assembly-CSharp] [--workers N]`. `--workers 0` = half the cores
(max 8); the tree is byte-identical, only the schedule changes; the build
writes `out/<id>/<name>/MANIFEST.json`. Gate with
`python tools/gate.py brace --fixture <id> --label <name>` (must print
0 unbalanced).

**Land a source fix:** repro first (probe script in temp dir, never in
repo), binary-safe patch (below), compileall, portable suite, targeted
`--mi` re-lifts, full-suite recount (failure SET must be byte-identical
to the triaged list), docs, commit, push. Decline-by-default: every
unproven shape keeps today's spelling; raw is always honest.

## Iron contracts (violations cause phantom diffs / flaky output)

- `il2cpp/*.py` are LF no-BOM (`*.py text eol=lf` pins the checkout; the
  launcher alone stays CRLF+BOM under `-text`). After any touch assert
  `data.count(b'\r') == 0` — a Windows text-mode write (Python
  `open(..., 'w')`, PowerShell redirection) still emits CRLF and flips a
  whole file. `tests/*.py`, `tools/*.py` and `*.md` are LF too.
- Never open the target for writing until assertions pass (build in
  memory, assert, write once); never re-derive backups from live files.
- `PYTHONHASHSEED=0` always — set iteration order leaks into temp names
  otherwise (project contract, shell-independent).
- Console note, about a specific shell rather than the project: in
  Windows PowerShell 5.1 there is no `head`/`tail`/`grep`/`rm`/`||`/`&&`,
  `>` redirect writes UTF-16, and paths with spaces need quoting. Git
  Bash has none of those restrictions; the byte rule above binds in
  every shell.
- GitHub is the history authority for the post-scrub history. The
  2026-09-28 scrub removed the licensed fixture and every full-body /
  disassembly artifact from all of it and pruned LFS, so every pre-scrub
  commit hash changed; the intended local backup bundle is no longer
  present (see `docs/public_release.md`), so hashes in older docs no
  longer resolve anywhere. Never track or publish game data or
  decompiled output (`fixtures/`, `out/` are ignored; older docs write
  these as `testgame/`, `final_out/`, `work/` — same rule, older names),
  never commit secrets, and never regen snapshots or promote output
  without an explicit user call. Stash-prove-clean before attributing a
  break to your change.

> **Historical sections below.** From `## In flight` down, the text is a
> stop-record timeline. It references `work/` scripts (`launch.ps1`,
> `work/cgate/patchlib.py`, `work/lib/*`), `%TEMP%\opencode` probe
> scripts, a machine-local `rebuild_verify.py`, e-MCP session mechanics,
> `final_out/`, `testgame/`, `bckups/` and `b*_out1/` trees that existed
> only on the authoring machines and are absent from this fork. Those
> names are history, not instructions; the live replacement is
> `fixtures/` + `out/<id>/<label>/` driven by `tools/fixtures.py` and
> `tools/gate.py` (see `docs/fixtures.md`), the probes are archived in
> `docs/probes/`, and the shipped gate scripts are `tools/`.

## In flight (2026-10-24)

- Fix 141 (2026-10-24, hand-synced from upstream `c3195dc` past the
  fixture-framework divergence): pass-2 phi merge marks an all-unknown join
  phi `_unk` (every incoming value missing or `_unk`; only when every
  predecessor was emitted this pass), so guard-join `objN` spray stops
  entering call args. Facepunch paired rebuild: 607 sprayed call lines -> 1;
  suites green — 2 pre-existing env failures (need the Unity.Burst.Unsafe
  image absent from the standing partial tree), zero pin moves. See
  `docs/todo.md` top.
- Fix 140 (2026-10-12, unresolved vtable-slot receivers): VIRT_CALL slot
  resolution falls back to the klass-load object (`vt_recv`), arg1 behind
  an sret buffer, or a type proven by an inlined castclass/isinst
  hierarchy check (`_note_cast_narrow`, rendered `((T)x).M()`); the sret
  struct-return fold also folds parameter/local/`arr[i]` receivers.
  Gate b19 = 454,955 (-2,542 vs b15; unresolved vtable sites 1,193 ->
  381; CS1955 250 -> 23; -45.1% vs r_base). Commit 72e3590. Portable
  1,322 passed; game 261 passed / 10 failed = 8 fix 137/139 pin moves + 2
  golden improvements (ReadSpan, GetBounds) -- re-pin awaiting approval.
  Gotcha: `self.regs.get` / `self.regs[...]` COUNT a use (and may bind a
  temp); side probes must read uncounted via `dict.get(self.regs, r)`.
- Fix 139 (2026-10-11, inline interface dispatch): `il2cpp/dec/ifaceprune.py`
  forces the inlined interface-table scan onto the resolve-helper arm
  (structural + liveness gates); the helper result carries the slot's
  MethodDef (`Expr._ifm`) so `call [entry]` renders `recv.I_Method(args)`.
  2,163/2,262 sites pruned. Gate b15 = 457,497 (-16,598 vs b13, zero
  parse codes; -44.8% vs r_base). Portable 1,318 passed; game 8 pin
  moves (4 fix 137 + 4 fix 139) awaiting re-pin approval. Follow-up
  (CS1955 `IEnumerator.Current` vtable-slot callee text) done by fix 140.
- Fix 137 (accessor sugar, call-shaped markers) + fix 138 (2026-10-11,
  undeclared for-head counters get a bare `int numN;` before the head,
  `_rename_locals`): gate b13 = 474,095 (-12,464 vs b12, CS0103
  -19,091, zero parse codes; -42.8% vs r_base). Portable 1,313 passed;
  game suite has exactly the 4 fix-137 pin moves (mi 26747 golden + 3
  mi 5694 temp-renumber pins) awaiting a user re-pin call. Next slice
  candidate: interface-offset-table scans read as 1-byte raw loads
  (2,320 CS0019 on for heads). See `docs/todo.md` top.
- Fix 135 (CS0019 slice): integer-only `object objN` temps are declared
  `int`/`long` (`_numeric_obj_retype`, highlevel.py). Gate -5,375
  (CS0019 -3,319, CS0266 -3,036); suites green. Pushed (`22a5186`).
- Fix 136: the same pass types float lanes as `float`/`double` (`realN`).
  Gate -1,237 (b10 = 492,867). One golden re-pinned (mi 23931).
- Compile-gate slices 125-133 are fast-forwarded onto `main` and pushed
  (2026-10-06, `8b2d724`, user call: one branch, no split branches or
  worktrees -- work each slice directly on `main` in the main checkout,
  one slice at a time). `final_out/` NOT promoted, goldens/pins NOT
  re-pinned. Fix 134 (raw loads keep native width) landed directly on
  `main`. Real Roslyn gate (`--strict --publicize --raw-addr`, through fix
  134, `work/cg8/b8`): 828,571 -> 499,479 errors (-39.7%). The 39 moved
  goldens/pins were re-pinned (user-approved, 2026-10-06): game suite
  263 passed / 0 failed, portable 1,294 passed. Next slice: CS0019
  `object op int`. Current state, the standard
  per-slice procedure (probe -> patchlib patch -> tests -> 10-group
  build -> gate -> delta review -> suites -> docs/commit) and e-MCP
  session mechanics: the 2026-10-06 handoff (local-only; see
  `docs/README.md` for the curated doc set).

- Fix 124 (wide raw stores byte-address their displacement) is merged
  on `main` (`d97dd15`, verified ancestor of HEAD 2026-10-25; the
  "on branch, not merged" wording above was stale — the branch no
  longer exists): paired Assembly-CSharp + whole 91-image tree gates clean, 9,339 changed
  bodies proven pure fix-124, 5 goldens re-pinned, suite 1,463/1,465.
  The 2 failures were this sandbox's named-pipe denial in
  `tests/test_game_parallel_build.py` (a bare `ProcessPoolExecutor(2)`
  reproduces it) — superseded 2026-10-24: the denial no longer
  reproduces here, `--workers` builds and that test run green
  (`docs/todo.md`; the historical handoff is local-only). Evidence:
  `validation_reports/review124_*` (local-only).
- Compiler-error backlog (process P1-P4, families C1-C10): the gates
  prove parseability, not compilability. Roslyn error count is the
  new primary metric. Both live at the top of `docs/todo.md`.

## Current state (2026-10-01, `main` clean; `final_out/` = r11)

Promoted 2026-10-01 on user call after a full rebuild from `main` `1cafd3f`
(twin single-field-return relax + box-only hetero-decl guard):
`python il2csharp.py testgame -o r11_out1 --strict --workers 8` gave 11,183
files / 114,458 bodies / 0 failed / 0 fallbacks / 0 type-emit failures.
Brace audit 0 unbalanced; tree-sitter parse gate bad=0 ERROR=0 MISSING=0.
Versus r10: 0 added, 0 removed, 2,838 files changed (top: mscorlib 368,
UIElementsModule 226, Assembly-CSharp 210). Per-file sha256 proof: 11,276
files, aggregate `735f2e9a…1707f`, 0 mismatches / 0 missing / 0 stale
(`validation_reports/promotion_r11.json`). Suite at landing: 1435 passed
(1197 portable + 238 game), goldens 64/64.

## Previous state (2026-09-28, `final_out/` was r10)

Promoted 2026-09-28 on user call without rebuilding (per-file sha256 proof:
11,276 files, aggregate `b0c87509…b9fe`, 0 mismatches / 0 stale; 302 files
changed vs r9; `validation_reports/promotion_r10.json`). The candidate came
from audit batch 3, five fixes across three layers: shared-body argument
lanes (the all-candidates slot classes rebuild the printed list, so a
float-parameter body no longer prints the stale RCX value and drops the real
XMM argument), icall overload selection from the runtime signature's own
parameter list (17 cells), literal-safe `$` sanitize + `_rename_locals`
masking (JSON.NET wire names and diffgram URIs survive), and five
per-instance runtime caches (the audit-batch-1 class). Strict rebuild:
11,183 files / 114,458 bodies / 0 failed / 0 fallbacks / 0 type-emission
failures in 1,465,953 ms (contended box); brace 0; parse 0/0/0/0; paired
sweep 0 crashes both sides, into_block 8,075/2,046 unchanged, unknown -57;
one golden moved (mi 80548) and reviewed. Later the same day the
2026-09-26 `--workers N` build was re-landed (it had been reverted bare)
with a heaviest-image-first submission order: a full 8-worker build is
byte-identical to `final_out` (11,276/11,276 files) and the instrumented
6-worker run measures 0.93 worker efficiency, so the remaining wall is
total work and box load, not tail order. Suite 1147 passed / 0 failed
(943 portable + 204 game). Deferred audit findings (stale destinations on
unmodelled instructions, value-type fragment discard, XMM0 clobber, array
stride) are filed in `docs/todo.md` with evidence.

Also on 2026-09-28 the repository history was scrubbed for public release:
`git filter-repo` removed the licensed fixture and every full-body /
disassembly artifact (golden archives, focused/structural dumps, raw
logs and diffs, `*.tail-args.jsonl.gz`), LFS objects were pruned, and the
history was force-pushed. Every pre-scrub commit hash changed; the old
history lives only in `il2csharp_prepurge_backup.bundle` (parent folder).
`testgame/` is local + git-ignored, and the tracked golden is hash-only
(`tools/make_goldens.py` defaults to hash-only; `--full` is local-only).
Checklist: `docs/public_release.md`.

## Previous state (2026-09-26, `main` clean; `final_out/` = r9)

Promoted 2026-09-26 (**r9**, full tree, all 91 images, from `e20f82f`):
strict rebuild 11,183 type files / 114,458 bodies / 0 failed / 0 structured
fallbacks / 0 type-emission failures in **1,085 s (18.1 min)**; brace **0
unbalanced**; parse **0 bad / 0 ERROR / 0 MISSING / 0 recovery nodes**; an
independent second build byte-identical (aggregate `73f4426d…c8821` both
sides); mirror-copied over `final_out` with a per-file sha256 proof, 0 stale
files. 918 of 11,276 files changed, file set identical, **net method
signature delta 0**. Census: fabricated pointer sites 97,531 → 83,314
(-14,217), shared 16,916 → 16,834 (net -82), `/* nothing */` 63 → 0 with
63 `return Neon.<variant>(...)`, shared calls with an invented trailing `0`
3,880 → 3,519, `indirect` -4, `goto`/`memN`/`qaddr` flat, `unknown` +53 in
59 files (typed-but-unknown frame slots replacing fabricated arithmetic).
One accepted regression, user-called and recorded: mi 23602
`StandingPeopleConcert.SpawnPeople` loses `Quaternion.Internal_FromEulerRad`
to a 9-candidate marker. Evidence in
`validation_reports/promotion_r9.json`. r7 and r8 are history.

Landed 2026-09-26 (one shared body, one argument list): an unresolved
shared-body **tail** is now bounded by the same largest-declared-arity proof
`_call` has used since 21j (`_shared_arity_cap` / `_shared_tail_keep`), so
one VA no longer prints `(x)` when called and `(x, 0)` when tail-jumped --
the `GetHashCode` forwarder family at `0x181b14c10` was the visible case.
Only a trailing run of literal `0` goes (callee-zeroed plumbing), so a
registry-missed sharer whose extra register is really read (`List<T>.CopyTo`'
s R8 at `0x180df9c30`) is untouched. Paired pre/post sweep over all 5,437
methods that `jmp` into a multi-candidate address (pre root = `HEAD`
versions of the three files, no stash): **349 bodies / 363 lines changed, 0
new crashes**, every changed line its pre-image minus the last `, 0`; 775
fires over 112 addresses, every one dropping exactly one argument. Calls and
resolved tails untouched. +18 portable / +6 game.

Landed 2026-09-26 (audit batch 2): the `mov rbp,rsp` frame is now a
tracked fact (`_rbp_frame`) instead of an inference from the register
value, so it survives the pass-2 phi merge -- 1,537 method bodies change,
**0 structural changes, 0 new crashes**, and fabricated `(T*)x - 0xNN`
pointer arithmetic falls 87,471 -> 73,302 tree-wide. `slot_var` now
sign-extends with `sdisp`, so one native home has one key. Accepted,
documented cost: +7 scalar-declared-with-float-RHS lines (550 -> 557 in
Assembly-CSharp, 3 of 60 changed files), a pre-existing lossy area.
Also landed (batch 1, output-neutral): three class-level `td.index` caches
made per-instance, `type_sizes` no longer negative (91 rows), Android
registration fallback gated on ELF.
A full-tree rebuild measures **1,085 s (18.1 min)** serial for 114,458
bodies (r9, two builds at 1,085/1,086 s); `--workers 8` measured 262.9 s
(2026-09-26) and 275.0 s (2026-09-28, box ~30% external load) with the
tree byte-identical.
Landed before that: identical-render shared collapse (70 sites),
shared-stub native disassembly comments, noreturn-shared forwarder
returns (63 Neon `/* nothing */` -> `return Target(args)`), r8
Assembly-CSharp promotion (ComputeStringHash x3 + stub comments; rest
of tree at r7). That full-tree promotion is now *sized*: 101 of 11,276
files differ from a fresh HEAD build, 95 comment-only or 1:1 renames, 6
to read.
Documented (no source change, markers stay honest): same-name
receiver-pick disproof (~1.9k sites need sidecar, not sig
elimination), constant-zero fold disproof (239 sites, 2 VAs).
Full suite: 1147 passed / 0 failed (943 portable + 204 game), verified
against the fixture this session. The parallel build is re-landed and
scheduled: `--workers N` in `cli.py` (default 1), merged with the
sunshine `--quiet`/`--json`/`--manifest`/`--bodies` flags, with heaviest
images submitted first (`_weighted_order`, native-method count);
`--workers 0` is half the cores (max 8); `--max-methods` and `--bodies`
force 1. A full 8-worker build is byte-identical to `final_out` r10
(11,276/11,276 files) and the instrumented 6-worker run measures 0.93
worker efficiency, so the remaining wall is total work and box load, not
tail order (TextMeshPro/TextCore are the longest images despite low
method counts). A `sub_` census then found the biggest output
population: 36,313 of 38,254 plain `sub_` sites (95%) point at IL2CPP
runtime helpers with no metadata candidate at all. Landing 1 of that
program recognizes nullary interface dispatch structurally
(`_iface_dispatch_arity` + `rt_iface`; 0x180002210/0x180002380), closes
the return from the interface instantiation, and binds the result at the
call; full strict build `r12_out1` is 696/11,276 files changed with 0
failed / 0 fallbacks, brace 0, parse 0/0/0, and Assembly-CSharp's helper
sites are 55 -> 0 with `?.Dispose()` folds. Landing 2 recognizes IsInst
structurally: the `typeof(T)` subset renders `obj as T` (9 AC calls),
opaque klass expressions keep `sub_`. Landing 3 recognizes the
Interlocked helper's `lock cmpxchg` body and renders the managed
`Interlocked.CompareExchange` (21 AC calls -> 0). Landing 4 recognizes
the out-of-line class-init helper and elides it, propagating the klass
value (3 AC calls, 861 tree-wide). Landing 5 names the interface
slow-path resolve helper `0x18043dc60` (`il2cpp_interface_get_method`,
2,446 sites -- the body disproves the old alloc/box label). Landing 6
resolves unanimous conversion families at caller-proven casts (5
`Angle`/`StyleFloat` sites -> `T.op_Implicit`; the 865-site
ToString spray is closed-declined, all shapes vacuous). Landing 7
names the bounds-checked element-address helpers
(`il2cpp_array_addr`, 764 sites). Landing 8 renders parameterized
interface dispatch (542 sites -> managed calls; the R9 first-touch
liveness guard, lazy arity choke for non-AC images, and a
single-field-struct return decline with enums exempt). Open, by
payoff: the rest of the codegen families (isinst klass-expr 5,802
sites, bounds slice B `&arr[i]`, multi-parameter dispatch,
untyped-R9 sites, single-field returns), unmodelled-instruction
invalidation (`insn.py`'s silent fall-through leaves a stale destination
live; probed, needs lane modeling first -- SHUFPS must co-land with
the MOVSS merge), Dec F5 literal-blind guards (inventoried, 0 corpus
hits), ToString/op_Implicit spray probe (865 sites, 1 VA
`0x1825b1150`, closed-declined), Cpp2IL
declaration cross-check (specified with prototype, not yet
implemented); then the sidecar program (phased, whole-tile
preference first) and a
full-tree promotion (user call). Suite is 1231 passed / 0 failed
(1012 portable + 219 game). Platform support (Linux/macOS binaries,
better Android) is recorded in `docs/todo.md` as deferred and not
planned soon.
