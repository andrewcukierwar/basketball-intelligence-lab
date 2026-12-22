# Agent run: learned minutes in the simulator

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #839 (follows #795 and #837)
- **Branch / commit / PR:** `claude/issue-839-sim-minutes`

## Objective and authorized scope

Give the #795 simulator #837's minutes and stat lines and test the joint player draws. Offline, no odds or published ratings.

## Work completed

- Protocol first, then `m12_sim_minutes.py`, tests and `docs/research/m12-sim-minutes.md`. The frozen simulator code is unchanged.

## Key decisions and discoveries

- **First attempt failed its rule** on points covariance between teammates: minutes that assume a player appears do not fit a simulator that
  divides by the chance of playing.
- The second attempt, recorded in the protocol before it ran, passes. It is the new offline simulator.
- Home and away correlation still fails on later seasons, as in #795.

## Verification performed

| Check | Actual result |
| --- | --- |
| #795's later points + rebounds + assists CRPS and win log loss | reproduced within 1e-9 (enforced) |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | No computational problem. Two report gaps (missing single-stat table, sums only about 240) fixed; not re-reviewed |

- **Private outputs:** `bil-frontier-out/839` (`inputs-r2.npz`, `constants-r2.json`, `results-r2.json`; the first attempt has no suffix).

## Next actions

Test refitting the simulator's constants each season, since the real home and away correlation fell after 2022-23.
