# Current state — 2026-12-01

> **2026-12-01 cleanup.** Repository history was rewritten: `validation_reports/`
> is untracked (regenerated on demand, see
> [`regenerating-reports.md`](regenerating-reports.md)) and `docs/` was curated
> to the live reference + per-release notes + `§NN` archives (index:
> [`README.md`](README.md)). Per-round plans, handoffs and the old todo ledger
> are local-only. Only `main` exists.

## Tree

- Branch `main`. Last landed work: rounds r47–r51 (native wide-shift operand
  casts, C3/C5), closed by the r51 final gate: **10,285 passed / 0 failed**
  (the gate run that closes a round; it exercises lifted bodies, not just the
  unit suite).
- Current north star: **recompilability + source similarity**
  ([`quality.md`](quality.md)). `tools/quality_gate.py` is **advisory** — a
  human reads the output; one scalar never vetoes a change.
- No output promotion and no golden/pin re-pin is authorized without a clean
  gated build.

## Tests

```
PYTHONHASHSEED=0 python -m pytest -q -m "not game"     # portable
PYTHONHASHSEED=0 python -m pytest -q --game limbus     # + archived game fixture
```

- Portable collection: **7,518** tests with a local `validation_reports/`,
  **8,054** counting the 536 game-marked ones.
- **39 test modules read `validation_reports/` (38 of them at import time).** With the tree
  absent they are dropped from collection and the terminal summary says so
  (`tests/conftest.py`); with a local copy they run unchanged.
- The fixtures (`fixtures/<id>/game/`, `fixtures/<id>/src`, `fixtures/<id>/build`)
  are **local-only**; a fresh clone has only `fixtures/registry.example.json`.
  Tests that need a real fixture skip (or fail with a missing-path error when a
  module hard-codes one) — that is an environment result, not a source result.
- Game-marked tests skip cleanly when their fixture is absent.

## Gates

```
python tools/gate.py brace|parse|sweep|compile|decl|all --fixture <id> --label <name>
python tools/quality_gate.py --fixture <id> --label <name> [--record]
```

Reports land in the local-only `validation_reports/<fixture>/<label>.<gate>.json`;
`--record` writes the local quality baseline. Last full game export (2026-11-26,
`limbus-live`): 26,564 `.cs` files / 191,507 bodies / 0 failed / 0 structured
fallbacks / 0 type-emit failures, brace 0, parse 0/0/0/0.

## Next

- Open families and their evidence live in [`reference.md`](reference.md) §2
  (next-up) and §6 (baselines, promotion, known artifacts); the working-loop
  rules are §4 and the gotchas §7.
- Correctness invariants that must not regress are in the root
  [`CLAUDE.md`](../CLAUDE.md) "Current invariants" block — read it before
  touching the lifter, structuring or the emitter.
- Historical reasoning (what was tried, what was reverted and why) is in
  [`archive/`](archive/) and [`reviews/`](reviews/); per-round stop records and
  the old ledger are local-only.
