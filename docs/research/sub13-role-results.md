# Better player minutes left game errors unchanged

**Workload only · [#735](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/735) · December 19, 2026 · Experimental development evidence**

On 2,460 regular-season games the learner reduced minute MAE from **5.207 to 4.484** (13.9%) and increased projected minutes on eventual participants from **92.40% to 94.48%**. The two versions of Rotation scored **13.1802 and 13.1804** margin RMSE. Retain the learned correction for workload research. It earned no game advancement. No stress games were rescored or enrolled.

## What was tested

The [prespecified screen](sub13-role-protocol.md) corrects Return's blanket assumption about unlisted players returning from a missed game. One fixed histogram gradient boosting model predicts unconditional minutes minus Return from prior appearances, the projected roles, missed games, earlier reports, current T−30 status and concurrent absences. Refit on strictly matured labels each Monday week. Keep every game and every uncovered fallback. Replace only the projected minutes in the unchanged #728 training and grading path. No #734 correction. Source pins, scores, counts and checks are in the [aggregate decision](sub13-role-decision.json).

The historical archive is a proxy for information delivery. A nonappearance can predate a trade or reflect a role change. The method cannot tell why the player sat. It cannot allocate minutes to anyone outside the existing ten-game pool. The conditional role features use prior player history exclusively. Only training labels and final scores use current-game boxes after their origin.

## Workload result

All arms share the union of projected players and actual participants. This includes players who appeared only in the box. Normalize the team to 240 minutes, average over players within each team, then give both teams and all games equal weight.

| Player forecast | MAE | RMSE | Minutes on participants |
| --- | ---: | ---: | ---: |
| pure39 | 7.3087 | 10.2444 | 83.51% |
| out | 5.5412 | 8.1948 | 94.31% |
| weighted | 5.5516 | 8.1686 | 94.52% |
| return | 5.2074 | 7.3728 | 92.40% |
| learned | 4.4836 | 6.5871 | 94.48% |

| Scope | Games | Return MAE | Learned MAE | Change | Weekly 95% |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 1230 | 5.2345 | 4.5321 | -0.7024 | -0.8744, -0.5452 |
| 2022–23 | 1230 | 5.1803 | 4.4351 | -0.7452 | -0.8308, -0.6574 |
| Pooled | 2460 | 5.2074 | 4.4836 | -0.7238 | -0.8205, -0.6343 |
| Heavy | 1716 | 5.1592 | 4.4539 | -0.7053 | descriptive |
| Unsupported | 41 | 6.0614 | 5.8008 | -0.2606 | descriptive |

Changes are learned minus original. The paired interval resamples all game errors from each chosen Monday week (10,000 draws, seed 535), including partial weeks at season edges. Heavy means at least 30 prior minutes designated Out across the teams. Unsupported games have at least one team fallback. The other team can still benefit.

**All five workload requirements passed.** Both seasons improved. Pooled MAE fell by more than 0.10 with the weekly upper bound below zero. Minute RMSE fell and participant share rose. The status-weighted rule still had a slightly higher participation share but over one additional minute of MAE.

## Who could be forecast

| Season | Team-games | Weekly fits | Learned | Return warm-up | Unsupported | Out player-games | Prior minutes Out | Team-games with a missing player | Missing player-games | Actual minutes outside pool |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 2460 | 23 | 2260 | 180 | 20 | 5582 | 70601.6 | 438 | 703 | 9078.8 |
| 2022–23 | 2460 | 25 | 2437 | 0 | 23 | 5081 | 63369.9 | 410 | 629 | 8120.6 |
| Pooled | 4920 | 48 | 4697 | 180 | 43 | 10663 | 133971.5 | 848 | 1332 | 17199.4 |

Out counts and lost pure39 minutes refer to supported teams only. All learned rotations respected 240 total minutes, a 48-minute ceiling and zero for players marked Out. None required a thin-rotation fallback after learning. The first 180 supported teams kept Return until 2,000 player rows matured. Historical pool omissions accounted for **1.46%** of actual minutes, or 3.50 minutes per team-game. They affected 848 of 4,920 team-games. The data here cannot separate first appearances, prolonged absences and transfers. Using a postgame roster to fill these gaps would leak the answer.

## Margin decision

Both forecasts use the same warm history, ratings, schedule, regression procedure and earlier-season calibration. The margin and win bias values are forecast minus actual. Log loss and biases are point safeguards. Slope is a diagnostic fit within the scored sample. Intervals use the same 50 Monday weeks and paired RMSE recomputation as #729.

| Sample | Original RMSE | Learned RMSE | Change | Weekly 95% | MSE − 169 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 13.7732 | 13.7663 | -0.0068 | -0.0530, 0.0399 | 20.512 |
| 2022–23 | 12.5592 | 12.5671 | 0.0079 | -0.0271, 0.0442 | -11.068 |
| Pooled | 13.1802 | 13.1804 | 0.0002 | -0.0292, 0.0292 | 4.722 |

| Scope | Arm | Margin bias | Win bias | Log loss | Brier | Calibration slope |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | rotation | 0.6816 | 0.0223 | 0.60931 | 0.21002 | 1.025 |
| 2021–22 | learned | 0.6635 | 0.0214 | 0.60585 | 0.20859 | 1.027 |
| 2022–23 | rotation | -0.2365 | -0.0189 | 0.63021 | 0.21978 | 0.855 |
| 2022–23 | learned | -0.2360 | -0.0192 | 0.63093 | 0.22007 | 0.834 |
| Pooled | rotation | 0.2225 | 0.0017 | 0.61976 | 0.21490 | 0.940 |
| Pooled | learned | 0.2137 | 0.0011 | 0.61839 | 0.21433 | 0.931 |

The learned arm passes the pooled log-loss and bias safeguards. Its first-season win bias is +0.0214, above 0.02 in that season alone. It missed both the required second-season improvement and the 0.05 pooled reduction. The interval includes zero. The single season below 13 already crossed that threshold before the adjustment.

**Why the margin result is flat.** As a descriptive check after the decision, let *x* be the change in predicted margin and *e* the actual margin minus original Rotation. The change in MSE equals mean(*x*²) minus twice mean(*x e*). Here the two terms were 0.6138 and 0.6079 squared points. The 0.0059 difference explains the small increase. The median absolute change in prediction was only 0.398 points. Just 364 of 2,460 moved by more than a point. Improved individual workload estimates did little to predict the original margin errors.

## Reproduce

Use [the locked setup](sub13-review.md#reproduce-725), including the OpenRAPM extra for scikit-learn, the same private historical inputs, and an unused output directory. The recorded run used a clean `8772d50c4c0d9b51c765228227ddedede1a659c3`. It requires exact parity with the original [development decision](sub13-development-a1.json) for Rotation and all four minute controls. Keep predictions private.

```sh
python -m bil.evaluation.sub13_role_screen --data "$ROOT/data" \
  --ratings "$V2/684/final-r1/ratings.csv" --output "$OUT/role"
```

Decision SHA-256 `f601b7c96a06f90432cf8596cd4e02b9e35b72f75c96d45e7be915bf8455d111`. The separately calculated checks used the sealed game rows, aggregated weekly by ISO year and week. They reproduced game scores and both sets of intervals, including MAE differences from saved per-game losses. They did not reconstruct individual player forecasts from the aggregate rows.
