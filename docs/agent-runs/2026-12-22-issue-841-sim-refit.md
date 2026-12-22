# Agent run: refit the simulator every season

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #841 (follows #795 and #839)
- **Branch / commit / PR:** `claude/issue-841-sim-refit`

## Objective and authorized scope

Test whether refitting the simulator's constants on the previous two seasons fixes its home and away correlation. Offline, no odds.

## Work completed

- Protocol first, then `m12_sim_refit.py`, tests and `docs/research/m12-sim-refit.md`. `m12_anchored.fit` now takes the seasons to fit on; its
  default is unchanged.

## Key decisions and discoveries

- The refit passes every #795 check on 2024-25 and 2025-26 together, but points + rebounds + assists CRPS is 0.05% worse with an interval
  above zero. **Not adopted** under the rule set in advance. It is a candidate for a sealed test.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | One finding: the speed check timed both seasons with the 2025-26 constants. Fixed and rerun with the same scores; not re-reviewed |

- **Private outputs:** `bil-frontier-out/841`.

## Next actions

None for the simulator before the trial.
