# Agent run: a daily EPM replica fitted to the exports

- **Date:** 2026-12-30
- **Status:** Completed; #1047 stays open
- **Related issues:** #1047
- **Branch:** `claude/issue-1047-daily-solve`

## Objective and authorized scope

The maintainer asked for a new replication attempt that reproduces the ratings in the EPM exports as exactly as possible, with every input we have. Game forecasts were set aside.

## Work completed

- `src/bil/models/epm_daily.py`: running sums, the daily possession regression, and a fit of the prior through that regression.
- `scripts/m15_epm_daily_inputs.py`, `scripts/m15_epm_daily.py`: inputs, skills, prior in three rounds, ratings for every date, score.
- [Report](../research/m15-epm-daily-replica.md) and ADR-0149.

## Result

2026–27, which taught no weight: total r 0.991, typical miss 0.40 per 100 (previous replica 0.972 and 0.71). Not exact.

## Key decisions and discoveries

- The exports are labels for this research model only (ADR-0149). Weights and ratings stay private.
- The prior's weights are fitted as they arrive in the ratings, without inverting the regression first. Inverting multiplied the noise.
- Days without games repeat the last run. Matchup and tracking files changed their units in 2026–27.
- Dropped, no gain: garbage time, other decay shapes, nonlinear features (they helped only players already seen), college and synergy data.

## Verification performed

| Check | Actual result |
| --- | --- |
| ruff, ruff format, mypy `src` | Pass |
| pytest, whole suite in four parts | 5,712 passed, 6 skipped |
| Independent review, Gemini 4 Neon (medium) | Two rounds. First: one blocker (career flags) and several smaller defects, fixed; the skills are still not held out by player, which the report states. Second: no blockers, "merge" |
| Exports rated | 1,699 of 1,702 dates; the last three need games after December 26 |

## Blockers and remaining risks

See "What is left" in the report. Private inputs are on this Mac (`bil-epm2-out/run`).

## Next actions

- The maintainer decides whether these ratings may be tried in the replica's game layer. Because they are fitted to EPM, ADR-0149 requires a new decision first.
- Build the play-in and cup final possessions; add games after December 26.
