# Agent run: BIL-Joint, one daily multi-target model

- **Date:** 2026-12-22
- **Status:** Completed; enrollment awaits the maintainer
- **Related issues:** #863, #862, #859, #763, #797
- **Branch:** `claude/issue-863-bil-joint`; Stress scored on the source tree sealed in the DEV record

## Objective and authorized scope

Replace the xRAPM and Kalman blend with one daily state-space model on our own possessions. Design on DEV only, and score Stress once after independent review.

## Work completed

- `src/bil/models/bil_joint.py`: the model. One filter over all players and teams at three correlated targets.
- `src/bil/evaluation/bil_joint_run.py`: `dev` and `stress`. The closing line reuses `bil_xrapm_pure_run close`.
- `bil_xrapm_pure.py`, `bil_xrapm_daily.py` and `bil_xrapm_daily_run.py` gained optional arguments. Their defaults are unchanged.
- Tests, [protocol](../research/m12-bil-joint-protocol.md), [report](../research/m12-bil-joint.md), three sealed JSONs and ADR-0098.

## Key decisions and discoveries

- On Stress `joint` scores 13.674, against 13.677 for `daily` and 13.706 for v10. It may replace `daily` and beats v10 under the protocol. Over eight seasons all three are level.
- The luck-adjusted and shot-quality targets miss some real skill. Giving each its own lasting gap was essential: without it, DEV was 0.09 worse.
- Reported standard errors are the filter's times 1.4, measured on 2018-19 to 2022-23.

## Failed approaches

- The first version ran three separate filters and used a stand-in for missing shot data. Review showed that this treats a guess as a measurement. The coupled filter replaced it.
- About 25 changes to single settings gave no clear gain. The protocol lists what was tried.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests in four parts | 4,330 passed, 6 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| v10 against its sealed forecasts, and #859's ratings after the shared edits | Gap exactly 0 |
| DEV forecasts remade in the Stress run | Change exactly 0 |
| Pre-score review, GPT-6.3 Astra at medium effort through Freehand | Blocked once, then clear to score |

## Blockers and remaining risks

- All seasons here have been seen before. Only new games can confirm the result.
- Live use needs possession and box-score updates every game day, and code that saves the state and adds one day.

## Next actions

- The maintainer decides whether to enroll `joint` for 2026-27.
- #797 can use the private ratings file, `bil-863-out/stress/ratings.parquet`. Sealed runs are in `bil-863-out/dev-r2` and `bil-863-out/stress`.
