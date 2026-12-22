# Agent run: Bayesian corrections to v10

- **Date:** 2026-12-22
- **Status:** Completed, negative result
- **Related issues:** #786, #785, parent #765
- **Branch / PR:** `claude/issue-786-bayes-corrections` (#852, protocol and code), `claude/issue-786-results` (results)

## Objective and authorized scope

Test whether earlier closing lines add to earlier results when correcting v10, under ADR-0093.

## Work completed

`bil.market_aware.corrections` with tests, a [protocol](../research/m12-bayes-corrections-protocol.md), one run, and a [report](../research/m12-bayes-corrections.md).

## Key decisions and discoveries

- Review found that `joint` and `results` had different settings grids, so the main test would not have isolated lines. They now share one grid, and
  `joint` without lines equals `results` exactly.
- Both tests failed. Later seasons improved by about 0.02 for every correction; this is reported only and is not grounds for a Pure change.

## Verification performed

| Check | Actual result |
| --- | --- |
| Focused tests, ruff, mypy; CI on #852 | Pass |
| Review of #852 (GPT-6.3 Astra, medium) | 3 blockers and 4 nits fixed; re-review found no blockers and 1 nit, also fixed |
| Registered run | Complete; private outputs in `bil-frontier-out/786/run1` |

## Next actions

#787, then #788.
