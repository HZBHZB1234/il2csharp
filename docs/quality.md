# Quality metrics — recompilability + source similarity

**Effective 2026-11-11.** These replace "round count / proof completeness" as the
north star. A change is judged by whether the *emitted C#* got better, not by
how much new machinery was added.

## Two primary metrics

### 1. Recompilability (hardest, cheapest to read)
- **Syntax errors (gated → must be 0).** A tree that does not parse is not a
  deliverable, full stop.
- **Binding errors (advisory).** Game images have no reference closure here
  (no `UnityEngine.dll`), so unresolved externals are expected noise — read the
  number, do not gate on it. For fixtures that DO compile against their real
  closure, binding is the sharper signal.
- Measure: `python tools/quality_gate.py --fixture <id> --label <tree>` prints
  `[RECOMPILE] syntax=… binding=…`; `tools/gate.py parse` remains the
  independent tree-sitter gate.

### 2. Source similarity (nearest thing to ground truth)
For fixtures that ship original C# under `fixtures/<id>/src`
(**unitask**, **survivors-roguelike-kit**): for every source method that
survives under the same name+arity, compare the lifted body to the source:
- `call_f1` — did it call the same methods
- `member_f1` — did it touch the same fields/properties
- `shape_cos` — is the statement shape the same
- `methods_with_full_call_recall` — how many methods call *everything* the
  source did

Measure: `tools/source_compare.py` (or `tools/quality_gate.py`, which wraps it
and averages). **limbus has no source** — similarity is n/a there.

## Structural proxy (for source-less fixtures: limbus, game images)

When no source exists, track readability/structure instead:
- `goto_per_1k` — goto density (lower is better; full0 baseline ≈ 4.6)
- `undef_temp_ratio` — fraction of files with an undeclared `objN/numN`
  temp (lower is better)
- `structured_ratio` — `if/while/for/foreach/switch` per goto (higher = more
  structure recovered)
- `avg_lines` — average lines per file (a gross inflation signal)

## "No worse than any checkpoint"

`validation_reports/quality_baseline.json` stores the recorded best per
fixture. `tools/quality_gate.py` compares each build against it and marks any
regressed metric `WARN`.

## ADVISORY, not mechanical — a deliberate policy

**A single scalar never vetoes a submission.** `quality_gate.py` is advisory by
default (`--strict` opts into CI veto). A human reads the report and may accept
a change that:
- trades one metric for another (e.g. +structure at a small similarity cost),
- restructures output while preserving semantics,
- fixes a real correctness bug even at a temporary readability cost.

The numbers inform judgement; they do not replace it. **Avoid rejecting sound
submissions because one mechanical number dipped — read the actual output.**

## Baseline record

| fixture | source? | primary metric |
|---|---|---|
| unitask | yes | call_f1 / member_f1 / shape_cos |
| survivors-roguelike-kit | yes | call_f1 / member_f1 / shape_cos |
| limbus | no | structural proxy + recompile syntax=0 |

Record a known-good tree with `python tools/quality_gate.py --fixture <id>
--label <good-tree> --record`. Do this only after reading the tree, not blindly.
