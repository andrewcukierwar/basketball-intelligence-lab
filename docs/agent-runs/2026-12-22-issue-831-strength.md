# Agent run: can v10 be tuned past the closing line?

- **Date:** 2026-12-22
- **Status:** Completed, pending merge
- **Related issues:** #831 (parent #763)
- **Branch / commit / PR:** `claude/issue-831-five-seasons`

## Objective and authorized scope

The maintainer asked on 2026-12-21 to keep strengthening the models against the closing line. Offline only. No odds as inputs.

## Work completed

- Protocol for each round committed before that round was scored. Report: `docs/research/m12-strength.md`.
- `m12_strength.py` re-solves v10's ratings and head quickly; `m12_strength_run.py` holds the first 23 arms and `m12_strength_learners.py`
  the last three. v10's own modules are imported and not edited.

## Key decisions and discoveries

- No arm passed, so v10 stays. Together with #781 and #782 that makes 34 changes tried on v10 and none kept.
- v10 ties the close. The best hindsight mix with the close gains only 0.03 to 0.05, so a large edge is unlikely.
- Team form, a looser team ridge and faster forgetting helped later seasons only. Register them for a sealed test; do not adopt them.
- Forked worker processes hang inside Apple's BLAS on this machine. Use spawned ones.

## Verification performed

| Check | Actual result |
| --- | --- |
| Re-solver against v10 | margins within 1e-12 |
| Full tests, ruff, mypy | Pass |
| Review by GPT-6.3 Astra (medium) | No blockers. Two differences from the protocol are now in the report |

- **Private outputs:** `bil-frontier-out/831/run1` and `831/round2`.

## Next actions

Test forecasts made earlier in the day, before the line settles.
