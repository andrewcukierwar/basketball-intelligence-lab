# M10d OpenRAPM played-date validation

Full OpenRAPM scored 418,479 matched regular-season possessions from 2,423 games in 2023–25 gold, and 210,318 possessions from 1,221 games in 2025–26 silver. The separate game-margin samples had 2,455 Gold and 1,225 Silver games. Gold was previously inspected. Silver was development-exposed. [Machine-readable results](openrapm-validation-results.json)

Shrinkage lowered possession MSE in both cohorts, with both paired intervals below zero. Box Adj’s incremental effect was inconclusive in both cohorts. The full pipeline improved on prior-informed RAPM in silver, while the gold interval included zero. Full OpenRAPM had higher possession MSE than frozen EI daily and DARKO daily in both cohorts. The DARKO and EI predictions include pre-possession context terms. OpenRAPM uses its scoring level and lineup ratings. [Shared context evaluation](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/376)

## Possession prediction

Mean squared error is in squared points per 100 possessions. Lower is better.

| Arm | Gold MSE | Silver MSE |
| --- | ---: | ---: |
| Zero-prior RAPM | 14,307.31 | 14,338.27 |
| Box prior | 14,310.61 | 14,341.15 |
| Box prior + Box Adj | 14,302.70 | 14,330.25 |
| Prior-informed RAPM | 14,294.70 | 14,327.49 |
| Prior RAPM + Box Adj | 14,295.11 | 14,324.73 |
| Prior RAPM + shrinkage | 14,292.67 | 14,322.09 |
| Full OpenRAPM | 14,293.68 | 14,321.25 |
| DARKO daily | 14,256.19 | 14,283.76 |
| DARKO box | 14,265.91 | 14,296.07 |
| Frozen EI daily | 14,257.77 | 14,285.90 |

Each difference below is full OpenRAPM minus the comparison arm. The 95% intervals bootstrap whole games. Box Adj is isolated by holding shrinkage in both arms. Shrinkage is isolated by holding Box Adj in both arms.

| Contrast | Gold difference (95% CI) | Silver difference (95% CI) |
| --- | ---: | ---: |
| Both stages vs prior RAPM | -1.02 (-2.99, +1.01) | -6.24 (-9.27, -3.28) |
| Box Adj | +1.01 (-0.35, +2.40) | -0.84 (-2.97, +1.21) |
| Shrinkage | -1.43 (-2.28, -0.58) | -3.48 (-4.81, -2.13) |
| Against frozen EI daily | +35.91 (+31.73, +40.26) | +35.35 (+29.28, +41.66) |
| Against DARKO daily | +37.49 (+33.49, +41.57) | +37.49 (+31.51, +43.45) |

## Game prediction

Margins use projected minutes and the frozen pace. The result file includes game and week 95% intervals for paired RMSE and log-loss differences, calibration bins and the actual-minutes diagnostic.

| Arm | Gold margin RMSE | Gold win log loss | Silver margin RMSE | Silver win log loss |
| --- | ---: | ---: | ---: | ---: |
| Full OpenRAPM | 14.129 | 0.6131 | 14.492 | 0.5924 |
| OpenRAPM with frozen EI #39 head | 14.226 | 0.6181 | 14.617 | 0.5992 |
| Prior-informed RAPM | 14.166 | 0.6126 | 14.695 | 0.5956 |
| DARKO daily | 14.061 | 0.6075 | 14.729 | 0.6073 |
| Frozen EI daily | 14.091 | 0.6082 | 14.759 | 0.6114 |
| Team daily | 14.091 | 0.6097 | 14.544 | 0.5948 |
| Home court | 15.735 | 0.6897 | 16.430 | 0.6873 |

In Silver, OpenRAPM lowered margin RMSE by 0.236 against DARKO daily (game-clustered 95% CI −0.410 to −0.070) and 0.267 against frozen EI daily (−0.460 to −0.080). Both week-clustered RMSE intervals include zero. Win log loss fell by 0.0149 and 0.0191, respectively, with both game- and week-clustered intervals below zero.

## Secondary diagnostics

The within-season WOWY statistic pairs season-level errors after removing team, home and playoff effects. It uses the full held-game sample. The forward season team-game ARMSE follows the pinned level refit and replacement-fill convention.

| Held-game contrast | Mean difference | Paired t (3 seasons) |
| --- | ---: | ---: |
| Both stages vs prior RAPM | -2.702 | -1.85 |
| Shrinkage | -1.012 | -3.88 |
| Box Adj | -1.579 | -1.33 |

| Forward season | OpenRAPM team-game ARMSE | Level-only ARMSE | Next-season RAPM Pearson r | Stability Pearson r |
| --- | ---: | ---: | ---: | ---: |
| 2022 → 2023 | 9.718 | 10.157 | 0.414 | 0.725 |
| 2023 → 2024 | 9.736 | 10.139 | 0.384 | 0.750 |
| 2024 → 2025 | 9.889 | 10.218 | 0.373 | 0.696 |

## Descriptive agreement

The completed-season reference overlaps the local published ratings in 19 seasons. The aggregate file includes Pearson and Spearman correlations, MAE, RMSE, top-20 overlap and the comparison with the final as-of snapshot. Published inputs were opened for this diagnostic after the freeze. The published ratings are by Nathan Walker. [Aggregate agreement](openrapm-agreement.json) · [OpenRAPM](https://openrapm.com)

| Season ending | Matched players | Pearson r | Spearman ρ | MAE | RMSE | Top-20 overlap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023 | 517 | 0.973 | 0.974 | 0.452 | 0.578 | 16 |
| 2024 | 539 | 0.969 | 0.967 | 0.524 | 0.681 | 17 |
| 2025 | 542 | 0.970 | 0.968 | 0.534 | 0.679 | 15 |
| 2026 | 556 | 0.952 | 0.948 | 0.638 | 0.807 | 14 |

## Artifact checks

The versioned package contains 544,295 daily player rows across five seasons and 9,566 completed-season player rows across 19 seasons. The package is available locally under `data/processed/openrapm/v1`. Every partition has a checksum. Daily fit-through and parent dates precede the cutoff. All final ratings are finite. The maximum absolute team-credit residual was 1.32e-08 against a tolerance of 1e-6. The numerical solver parity evidence and prior held-back runtime measurements are recorded separately. [Solver parity](openrapm-development.md#pre-2023-descriptive-adapter) · [Held-back replay](openrapm-held-back-development.md)

The restarted main replay process tree peaked at 4.28 GiB in 15-second resident-memory samples. The host restart left 854 valid daily snapshots, which were retained. The recovery verified the original development freeze and reproduced the saved outer donor digests wherever available.

## Clock and scoring

This historical replay uses the pinned BIL gold and silver warehouse and `game_date < cutoff` under ADR-0051. The November 2026 backfill timestamps identify the input revisions. The 2023–25 gold cohort was previously inspected, and the 2025–26 silver cohort was development-exposed. Booster and shrinkage parents were finished seasons. Each donor's fit omitted its held games before building box features and shot expectation pools. [Archive receipts](openrapm-coverage.json) · [Reference build and proxies](openrapm-reference.md)

The committed freeze fit the seven game-margin heads on 2,460 regular-season games in 2021–22 and 2022–23. The scorer uses the exact matched DARKO possession keys and raw outcomes. Each OpenRAPM possession prediction adds centered lineup contributions to the eligible historical raw scoring mean. Pregame margins use the shared projected minutes and frozen pace. The results also include OpenRAPM with the frozen EI #39 head and an evaluation-only actual-minutes slice. [Committed freeze](openrapm-freeze.json) · [Shared benchmark](darko-dpm-validation-v2.md)

## Gaps

Season height and weight, stable-row box exposures, starts and event ownership use the documented BIL proxies. Daily hustle remains missing. The descriptive run uses pinned complete-season hustle totals where archived. Shots without resolved distances stay outside the affected zone counts. Special free throws without a stable possession stay outside the corresponding target adjustments. The replay uses eight box-training seasons and fit-specific type standardization. The playoff three-point proxy pools games in half A. Matched LEBRON, PIPM and BPM results were still pending in #318, #332 and #338.
