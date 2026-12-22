# Agent run: daily updating and past-only weights on xRAPM-Pure

- **Date:** 2026-12-22
- **Status:** Completed; enrollment awaits the maintainer
- **Related issues:** #862, #859, #763
- **Branch:** `claude/issue-862-daily-precision`; Stress scored on the source tree sealed in the DEV record

## Objective and authorized scope

Test daily updating, past-only blend weights, and both, against #859's weekly model. Choose on DEV only, and score Stress once after independent review.

## Work completed

- `src/bil/evaluation/bil_xrapm_daily.py`: daily inputs for xRAPM, a faster season solve, and the learned weight.
- `src/bil/evaluation/bil_xrapm_daily_run.py`: `dev` and `stress`. The closing line reuses `bil_xrapm_pure_run close`.
- `bil_xrapm_pure.py`, `bil_xrapm_pure_run.py` and `m12_strength.py` gained optional arguments. Their defaults are unchanged.
- Tests, [protocol](../research/m12-xrapm-daily-protocol.md), [report](../research/m12-xrapm-daily.md), three sealed JSONs and ADR-0097.

## Key decisions and discoveries

- `daily` was chosen on DEV. On Stress it scores 13.677 against 13.690 weekly, −0.013 [−0.028, +0.001].
- Learned weights land near the fixed one third and add nothing.
- Weights fitted to possessions hurt games. They fit the lineups that played, while forecasts use projected minutes.
- v10's player list depends on later seasons. The daily arms fix this; the effect on DEV is less than 0.0003 RMSE.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests in four parts, on the scored source tree | 4,302 passed, 6 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| `weekly` against #859, and v10 against its own sealed forecasts | Gap exactly 0 |
| DEV forecasts remade in the Stress run | Change exactly 0 |
| Pre-score review, GPT-6.3 Astra at medium effort through Freehand | Blocked once, then clear to score |

## Blockers and remaining risks

- All seasons here have been seen before. Only new games can confirm the result.
- Live use needs possession and box-score updates every game day.

## Next actions

#863 builds one joint model in place of the two blended ones. Private outputs are in `bil-862-out/dev-r2` and `bil-862-out/stress`.
