# OpenRAPM v3 validation

This historical ADR-0051 replay uses `game_date < cutoff`. Gold 2023–25 was previously inspected and its archive was captured November 23, 2026. Silver 2025–26 was development-exposed and its archive was captured November 28, 2026. [Archive receipts](openrapm-coverage.json) · [v3 freeze](openrapm-freeze-v3.json)

## Pre-2023 development gate

The paired control uses the same v3 fit with opening-day carry only. The candidate also carries unplayed players and limits reliance on a player's first few possessions. The inactive carry tapers from day 14 to half strength by day 45. Observed-player ratings and league scoring levels matched the same-fit control exactly from day 45 onward.

| Season | Days 1–14 possessions | Control MSE | v2 MSE | v3 MSE | Day 45+ control / v2 / v3 MSE | Day 45+ v3 minus v2 (95% CI) | Max sparse first-week total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2021 | 17,747 | 14,022.401 | 14,012.301 | 14,009.733 | 14,185.388 / 14,185.024 / 14,185.261 | +0.237 (-1.061, +1.509) | 5.000 |
| 2022 | 17,981 | 14,065.216 | 14,049.420 | 14,047.255 | 14,080.894 / 14,080.374 / 14,080.890 | +0.517 (-0.480, +1.487) | 5.000 |

| Season | Matched player IDs | First post-opening box SD, control → v3 | Prior RAPM SD, control → v3 | Day 2 / Day 3 observed box SD ratio |
| --- | ---: | ---: | ---: | ---: |
| 2021 | 47 | 1.239 → 0.488 | 4.288 → 2.144 | 1.359 |
| 2022 | 45 | 1.202 → 0.557 | 4.648 → 2.257 | 1.225 |

[Development metrics](openrapm-development-v3-results.json)

## Matched outer forecasts

| Cohort | Possessions / games | Margin games | Possession MSE v1 → v2 → v3 | Margin RMSE v1 → v2 → v3 | Win log loss v1 → v2 → v3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gold | 418,479 / 2,423 | 2,455 | 14,293.680 → 14,292.503 → 14,291.989 | 14.129 → 14.080 → 14.010 | 0.61307 → 0.61080 → 0.60653 |
| Silver | 210,318 / 1,221 | 1,225 | 14,321.250 → 14,320.055 → 14,318.924 | 14.492 → 14.529 → 14.433 | 0.59237 → 0.59538 → 0.58700 |

Ablations compare full OpenRAPM with the paired arm that omits the named component. Negative values favor the full arm.

| Cohort | Component | Possession MSE delta v1 → v2 → v3 | Margin RMSE delta v1 → v2 → v3 | v3 game-clustered 95% possession CI | v3 game-clustered 95% margin CI |
| --- | --- | ---: | ---: | ---: | ---: |
| Gold | Box Adj | 1.009 → 1.089 → 0.547 | 0.022 → 0.040 → 0.002 | -0.915, +2.040 | -0.046, +0.054 |
| Gold | Shrinkage | -1.433 → -2.327 → -1.706 | -0.019 → 0.004 → -0.073 | -2.584, -0.808 | -0.130, -0.017 |
| Silver | Box Adj | -0.839 → -1.222 → -3.289 | 0.010 → -0.009 → -0.129 | -5.896, -0.946 | -0.222, -0.035 |
| Silver | Shrinkage | -3.477 → -3.013 → -3.628 | -0.123 → -0.080 → -0.155 | -4.857, -2.412 | -0.249, -0.062 |

Box Adj did not lower both forecast errors in both cohorts. The frozen ablation records the remaining limitation.
The full result includes confidence intervals and forward diagnostics. DARKO and EI include pre-possession context terms in their native possession predictions. [Matched results](openrapm-validation-v3-results.json) · [Shared context issue](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/376)

## Published agreement

Pearson correlations compare BIL descriptive ratings with the published ratings by Nathan Walker. The v1 offense and defense correlations were recomputed from its frozen descriptive artifacts against the same published file.

| Season | Offense v1 → v2 → v3 | Defense v1 → v2 → v3 | Total v1 → v2 → v3 |
| --- | ---: | ---: | ---: |
| 2024 | 0.955 → 0.965 → 0.965 | 0.948 → 0.939 → 0.926 | 0.969 → 0.971 → 0.974 |
| 2025 | 0.953 → 0.964 → 0.962 | 0.951 → 0.937 → 0.907 | 0.970 → 0.975 → 0.973 |
| 2026 | 0.949 → 0.961 → 0.956 | 0.881 → 0.859 → 0.814 | 0.952 → 0.956 → 0.941 |

Defense by BIL exposure provides a matched-player check on the Silver agreement drop. Counts of matching target hustle files show whether the completed-season overlay was available.

| Season | Defense r below 1,000 possessions (players) | Defense r at least 1,000 possessions (players) | Target hustle files |
| --- | ---: | ---: | ---: |
| 2024 | 0.910 (192) | 0.943 (347) | 2 |
| 2025 | 0.871 (184) | 0.930 (358) | 2 |
| 2026 | 0.713 (181) | 0.862 (375) | 2 |

The exposure and feed checks are descriptive. They do not establish which source or model difference caused the Silver gap. [Agreement metrics and slopes](openrapm-agreement-v3.json)

## Artifact health

| Check | Result |
| --- | ---: |
| Registered shot seasons | 19 |
| Recovered stable three-point distances | 162,239 |
| Maximum missing three-point fraction | 0.000% |
| Active warm-up / line / adjusted donors | 15 / 10 / 9 |
| Quarantined stage receipts | 4 |
| Smallest adjusted scale among active mature donors | 1.094 |
| Largest low-exposure first-week total across all as-of seasons | 5.000 |
| Verified partitions | 29 |
| Verified ratings rows | 705,022 |
| Maximum team-credit residual | 7.19e-11 |

The upstream spread-held projection controls within-team width. Exact team totals are reapplied for traded players. The upstream booster parameters are pinned. BIL's shorter archive and the pinned defensive minimum leaf size limit defensive prior calibration. The health receipt records the actual donor box and adjusted scales and the pooled anchors for every rating partition.

| Forward pair | Prior-season zero-exposure carry rows excluded |
| --- | ---: |
| 2022 → 2023 | 171 |
| 2023 → 2024 | 89 |
| 2024 → 2025 | 125 |

The checksum-indexed local package is at `data/processed/openrapm/v3`. Its health report verifies exact opening carries and strict played-date chronology.
