# OpenRAPM v2 fidelity replay

The v2 replay uses the pinned warehouse and `game_date < cutoff` under ADR-0051. The Gold 2023–25 model rows were captured on November 23, 2026 and were previously inspected. The Silver 2025–26 model rows were captured on November 28, 2026 and were development-exposed. The archive receipt times identify revisions for the historical replay. [Receipt ranges](openrapm-coverage.json) · [Committed v2 freeze](openrapm-freeze-v2.json) · [v1 report](openrapm-validation.md)

## Development decision

The v2 policy uses the preceding season's clean terminal as-of snapshot on opening day, carries players with zero current-season exposure and tapers early ratings and the league scoring level toward that prior. The paired candidate lowered calendar Days 1–14 possession MSE in both development seasons.

Both arms use the same v2 box, Box Adj and shrinkage fits. The box-rate split-half padding returns zero when no season has enough players in both halves. That can leave one-game box counts unpadded. The separate free-throw target uses `mom_k`, which falls back to 40 attempts when fewer than 20 players qualify. The candidate adds a prior weight equivalent to 15 league games, tapered to zero at calendar day 45. The late check found bit-for-bit equal ratings and scoring levels for observed players. The late MSE can still change because returning players have prior ratings in the candidate.

| Development season | Days 1–14 possessions | Control MSE | Candidate MSE | Delta | Day 45+ delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2021–22 | 17,747 | 14,018.52 | 14,012.30 | -6.22 | -0.180 |
| 2022–23 | 17,981 | 14,060.65 | 14,049.42 | -11.23 | -0.033 |

| Season | First post-opening players, control → candidate | Observed box SD | Observed prior RAPM SD | Scoring level |
| --- | ---: | ---: | ---: | ---: |
| 2021 | 47 → 544 | 1.24 → 0.50 | 4.45 → 2.19 | 104.61 → 108.85 |
| 2022 | 45 → 613 | 1.20 → 0.56 | 4.82 → 2.29 | 107.22 → 108.62 |

The standard deviations compare the same player IDs in candidate and control.

### Box Adj development ablation

| Season | Selected full-season OpenRAPM possession MSE | Same arm without Box Adj |
| --- | ---: | ---: |
| 2021 | 14,145.72 | 14,144.74 |
| 2022 | 14,064.27 | 14,065.24 |

The separate 2022–23 game-margin check used coefficients fitted on 2021–22. Among 1,230 games, full OpenRAPM RMSE was 12.872 and prior RAPM with shrinkage was 12.933. Both development years were then used to fit the v2 heads.

[Development receipt](openrapm-development-v2-results.json)

## Matched outer evaluation

Possession MSE uses the matched raw model-point outcomes in squared points per 100 possessions. DARKO and EI include pre-possession context, and OpenRAPM uses the league level and lineup terms. [Shared context evaluation](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/376)

| Cohort | Possessions / games | Margin games | Full v1 → v2 possession MSE | Full v1 → v2 margin RMSE | Box Adj margin RMSE delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gold 2023–25 | 418,479 / 2,423 | 2,455 | 14,293.68 → 14,292.50 | 14.129 → 14.080 | +0.040 |
| Silver 2025–26 | 210,318 / 1,221 | 1,225 | 14,321.25 → 14,320.06 | 14.492 → 14.529 | -0.009 |

Differences are full v2 OpenRAPM minus the listed comparator. The 95% intervals cluster by game.

| Cohort | Comparison | Possession MSE delta (95% CI) | Margin RMSE delta (95% CI) |
| --- | --- | ---: | ---: |
| Gold 2023–25 | Box Adj ablation | +1.089 (-0.328, +2.512) | +0.040 (-0.021, +0.101) |
| Gold 2023–25 | Shrinkage ablation | -2.327 (-3.157, -1.525) | +0.004 (-0.048, +0.054) |
| Gold 2023–25 | DARKO daily | +36.315 (+32.284, +40.459) | +0.019 (-0.092, +0.132) |
| Gold 2023–25 | Frozen EI daily | +34.737 (+30.558, +39.082) | -0.011 (-0.119, +0.102) |
| Silver 2025–26 | Box Adj ablation | -1.222 (-3.263, +0.708) | -0.009 (-0.099, +0.088) |
| Silver 2025–26 | Shrinkage ablation | -3.013 (-4.154, -1.835) | -0.080 (-0.170, +0.012) |
| Silver 2025–26 | DARKO daily | +36.293 (+30.214, +42.359) | -0.199 (-0.367, -0.032) |
| Silver 2025–26 | Frozen EI daily | +34.151 (+27.918, +40.347) | -0.230 (-0.417, -0.051) |

Box Adj's incremental possession and game-margin effects were inconclusive in both cohorts. The point estimates were adverse in Gold and favorable in Silver. In Silver, v2 lowered margin RMSE and win log loss against both DARKO and EI on game-clustered intervals. The corresponding week-clustered intervals excluded zero for win log loss and included zero for margin RMSE.

The DARKO and EI arrays came from the checksum-verified v1 capture under unchanged benchmark pins. The full results contain week-clustered margin and win intervals, calibration bins, the actual-minutes diagnostic, WOWY and the forward-season comparison. [Machine-readable results](openrapm-validation-v2-results.json)

## Defensive prior and published agreement

| Season | v1 → v2 full-season box defensive scale | Published O / D / total Pearson r | Published O / D / total scale slope |
| --- | ---: | ---: | ---: |
| 2021–22 | 2.621 → 2.809 | 0.960 / 0.947 / 0.973 | 1.083 / 0.982 / 1.065 |
| 2022–23 | 3.162 → 2.909 | 0.969 / 0.940 / 0.978 | 1.045 / 0.850 / 0.994 |
| 2023–24 | 4.442 → 3.584 | 0.965 / 0.939 / 0.971 | 1.054 / 0.907 / 0.993 |
| 2024–25 | 3.955 → 3.716 | 0.964 / 0.937 / 0.975 | 1.044 / 0.795 / 0.958 |
| 2025–26 | 3.825 → 3.602 | 0.961 / 0.859 / 0.956 | 1.005 / 0.760 / 0.909 |

The full-season defensive box scale moved toward upstream's reported 0.93–1.39 range in all three outer seasons. The v2 estimates remained above that range.

The separate descriptive comparison spans 19 seasons and uses the published OpenRAPM ratings by Nathan Walker. Scale slopes regress BIL ratings on published ratings with an intercept. [Aggregate agreement](openrapm-agreement-v2.json) · [OpenRAPM](https://openrapm.com)

## Event coverage and artifact checks

The shot-detail recovery matched event, shooter, team, shot type and result against pinned archives. Missing stable three-point distances fell to zero in 2022–23 (12,659 of 79,173 recovered), 2023–24 (13,213 of 81,339) and 2024–25 (14,139 of 85,714).

The local versioned package is at `data/processed/openrapm/v2`. It contains 29 verified partitions and 705,022 player-date rows, including independently fitted terminal snapshots. The package checker verified exact opening carry, parent and player chronology, finite final ratings, checksums, and a maximum team-credit residual of 1.68e-08 against the `1e-6` tolerance.
