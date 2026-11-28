# `validation_reports/` is local-only

The tree is **not tracked** (untracked and git-ignored since the 2026-12-01
history rewrite). The repository keeps only reproducible inputs; evidence is
regenerated on demand.

## What used to live there, and whether it can be regenerated

| Content | Regenerable? | How |
|---|---|---|
| Gate reports `validation_reports/<fixture>/<label>.<gate>.json` | yes | `python tools/gate.py <brace\|parse\|sweep\|compile\|decl\|all> --fixture <id> --label <label>` |
| Quality baseline `validation_reports/quality_baseline.json` | yes | `python tools/quality_gate.py --fixture <id> --label <label> --record` |
| Release manifest `validation_reports/SHA256SUMS.txt` | yes | `sha256sum` listing of the released tree (`tools/verify_release.py` also accepts `SHA256SUMS.txt` at the repo/tree root) |
| Frozen per-round scout evidence (`rNN_scout/rule.py`, `facts.py`, `pins.json`, `census.json`, `ab_result.json`, `compilecheck/`, …) | **no** | each round recorded the probes / A-B runs it actually executed against one specific build; the tree is a snapshot, not a script. It is kept only in the maintainer's local backup. |

Everything else the tools write (diff dumps, per-method quality JSON, source
comparisons, manifest files) is reproducible from a build.

## Effect on the test suite

39 test modules read that tree (38 of them **at import time**) (scout `rule.py` / `facts.py`
mirrors, `pins.json`, `census.json`, `ab_result.json`, `verdict.json`). When
`validation_reports/` is absent, `tests/conftest.py`'s `pytest_ignore_collect`
skips collection for those modules and the terminal summary prints how many
files were skipped — the rest of the suite is unaffected. With a local copy
present (the maintainer machine, or after regenerating the gate reports) the
modules run as before.

`tests/*_pins.json` files are tracked: they are small, authored fixtures and do
not depend on the report tree.

Those modules are also marked `pytest.mark.evidence` by `tests/conftest.py`, so
a clean checkout can run an explicit portable suite:

```
PYTHONHASHSEED=0 python -m pytest -q -m "not game and not evidence"
```

The maintainer's full gate (with the local evidence tree present) stays
`-m "not game"`: the marker is selection metadata, not a skip.  A new test that
reads `validation_reports/` picks up the marker automatically; do not
hand-annotate it.
