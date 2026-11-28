# Docs index

Curated set (2026-12-01 reorg). Per-round plans, handoffs and the old todo
ledger were local-only history and were removed from this repository; what
survives here is the live reference, the per-release notes, and the
`§NN`-owning archives.

## Start here (live)

- [`fixtures.md`](fixtures.md) — **how to run against real games**: the
  `fixtures/` registry, `out/` trees, the gate matrix, compare/promote, and
  how game tests skip cleanly. Read this before building or gating anything.
- [`quality.md`](quality.md) — **current quality metrics**: recompilability +
  source similarity are the north star; the gate is advisory, not a
  mechanical veto.
- [`todo.md`](todo.md) — **current state**: what landed, the test suite,
  the gates, and next priorities.
- [`regenerating-reports.md`](regenerating-reports.md) — `validation_reports/`
  is **local-only** (untracked). How to regenerate the gate reports and the
  quality baseline, what cannot be regenerated, and how the test suite
  behaves without it.
- [`il2cs-warm.md`](il2cs-warm.md) — **the warm daemon**:
  `tools/il2cs_warm.py` keeps one decompiler process alive so a question
  costs milliseconds instead of a slow cold load.

## Reference

- [`reference.md`](reference.md) — working-loop rules (§4), baselines /
  promotion / known artifacts (§6), gotchas (§7), next-up families (§2).
  Read §4 and §7 before any nontrivial change.
- [`construct-mapping.md`](construct-mapping.md) — what native constructs
  recover as what C#, implementation notes, and limitations. Read it before
  assuming a construct is unhandled.
- [`public_release.md`](public_release.md) — what must never be published
  (licensed fixtures, decompiled trees) and the scrubbed-export checklist.
- [`limbus-v39-test-migration.md`](limbus-v39-test-migration.md) — fixture /
  test migration record for the v39 build.

## History (read-only)

- [`archive/`](archive/) — the `§NN` section owners: `batches-a.md`…`batches-e.md`,
  `reviews-log.md`, `numbers-backlogs.md`, `todo-archive.md`.
- [`reviews/`](reviews/) — per-release notes: `REVIEW.md` (Review 77) and
  `REVIEW78.md`–`REVIEW87.md`, plus `REPLACEMENT.md` (release handoff).
- Audit notes cited by source comments: `audit-*.md`, `round6-backlog.md`,
  `round10-plan.md`, `artifact-fix-report-2026-11-13.md`, and
  `plans/2026-11-16-pyo3-rust-feasibility.md`.

## Section map (`§NN` cross-references)

Every `§NN` reference in the repo resolves against these files:

| Section | File |
|---|---|
| §§0av–0be (review records) | `docs/archive/reviews-log.md` |
| §0, §§0b–0g | `docs/archive/batches-a.md` |
| §§0h–0q | `docs/archive/batches-b.md` |
| §§0s–0ak (file order) | `docs/archive/batches-c.md` |
| §§0aj–0ab (file order) | `docs/archive/batches-d.md` |
| §§0aa–0r (file order) | `docs/archive/batches-e.md` |
| §§1, 3, 8 | `docs/archive/numbers-backlogs.md` |
| §§2, 4, 5, 6, 7 | `docs/reference.md` |

- Batch sections after §0u are filed out of chronological order (newest
  first); the table follows file order, which is what `§NN` references assume.
- `validation_reports/` is local-only now; its frozen `summary.json`
  records still spell their original `../../REVIEWnn.md` paths and were
  deliberately not rewritten.
- Two code comments keep pre-reorg spellings: `il2cpp/dec/flow.py`
  ("new.md section 4" = `docs/reference.md` §4) and `il2cpp/lifter/insn.py`
  ("todo.md 0l" = `docs/archive/batches-a.md` §0l).
