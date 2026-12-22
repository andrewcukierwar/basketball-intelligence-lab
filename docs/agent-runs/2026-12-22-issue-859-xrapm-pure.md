# Agent run: v10 without outside ratings

- **Date:** 2026-12-22
- **Status:** Completed; enrollment awaits the maintainer
- **Related issues:** #859, #763, #783
- **Branch / commit / PR:** `claude/issue-859-xrapm-pure`, PR #860; Stress scored at `a1db01c5`

## Objective and authorized scope

Build a BIL model with no Core6 or SportsDataverse (SDV) ratings that matches or beats v10, choose it on DEV only, and score Stress once after independent review.

## Work completed

- `src/bil/models/bil_xrapm_pure.py`: box features, weekly box prior, possession Kalman filter and game projection.
- `src/bil/evaluation/bil_xrapm_pure_run.py`: `dev`, `stress` and `close`, with seals and refusal checks.
- `m12_strength._season` takes an optional solver, so the candidate can use the #691 one. Its default is unchanged.
- Tests, [protocol](../research/m12-xrapm-pure-protocol.md), [report](../research/m12-xrapm-pure.md), three sealed JSONs and ADR-0096.

## Key decisions and discoveries

- Stress RMSE is 13.690 against v10's 13.706, −0.016 [−0.035, +0.004]. DEV is 12.976 against 12.953, so the issue's DEV target was missed.
- The Kalman improves plain xRAPM by 0.022 [0.005, 0.038] on Stress.
- An early prototype looked level with v10 on five seasons because it leaked. It rated players after absorbing the week whenever that week's first game was not on a
  Monday. Those scores were discarded.
- The best internal blends on DEV landed near 12.97 to 12.98. The protocol lists them, including the failures.

## Verification performed

| Check | Actual result |
| --- | --- |
| Full tests in four parts, at `c04f695a` | 4,274 passed, 6 skipped |
| This issue's tests, at `c5d7f8e9` | 33 passed |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| v10 against its sealed forecasts | Gap exactly 0 |
| DEV forecasts remade in the Stress run | Change exactly 0 |
| Build without any Core6 or SDV rating files | Pass, same forecasts |
| Pre-score review, GPT-6.3 Astra at medium effort through Freehand | Blocked twice, then clear to score |
| Final review of the report, same reviewer | Approved; its four wording and rounding corrections are applied |

## Blockers and remaining risks

- All seasons here have been seen before. Only new games can confirm the result.
- The runner reads fixed files through 2025-26. There is no live path yet.

## Next actions

Maintainer: decide whether to run `xrapm4_kalman` beside v10 on 2026-27 games. If yes, open an issue for the live weekly inputs and a frozen copy.
Private outputs are in `bil-859-out/dev-r3` and `bil-859-out/stress`.
