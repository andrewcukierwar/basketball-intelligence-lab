# Standalone BIL xRAPM and the value of each family (#780)

`retrospective_exposed`, `prospective_claim: false`. Every signal uses the same
`Return-EB-v6` minutes, games and context. v10's solver is recompiled with one line that
records its weekly player maps, and the run fails unless it reproduces the sealed v10 stress
margins (maximum gap 0.0e+00). No market input; nothing tuned.
Full record: [m12-pure-families.json](m12-pure-families.json). Code:
`bil.evaluation.m12_pure_families`.

Two heads are used. **Common** is the Frontier head, with no rating-derived side feature.
**Side** is v10's head, with its offence/defence asymmetry, warm history and the
offence × defence product. Those features are built from xRAPM and SDV ratings, so a "side"
cell that drops a family still contains it through them.

## Standalone signals, common head

| Signal | Stress RMSE | Gold | Silver | Log loss | Dev RMSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| Core6 (six replicas) | 13.794 | 13.668 | 14.044 | 0.5841 | 13.043 |
| BIL xRAPM family (3 xRAPM + xSPM) | 13.717 | 13.633 | 13.885 | 0.5817 | 12.990 |
| BIL xRAPM without xSPM | 13.709 | 13.616 | 13.894 | 0.5811 | 12.994 |
| xRAPM, luck target | 13.725 | 13.648 | 13.880 | 0.5819 | 13.026 |
| xRAPM, actual target | 13.714 | 13.615 | 13.909 | 0.5814 | 12.989 |
| xRAPM, 50/50 target | 13.739 | 13.634 | 13.946 | 0.5825 | 13.011 |
| xSPM | 13.827 | 13.767 | 13.946 | 0.5877 | 13.036 |
| SDV current impact | 13.816 | 13.683 | 14.078 | 0.5844 | 13.041 |

## Family combinations (fixed v10 weights, renormalized after removals)

| Signal | Stress RMSE | Gold | Silver | Log loss | Dev RMSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| core6 · common | 13.794 | 13.668 | 14.044 | 0.5841 | 13.043 |
| core6 · v10 side features | 13.767 | 13.632 | 14.034 | 0.5834 | 13.002 |
| xrapm · common | 13.717 | 13.633 | 13.885 | 0.5817 | 12.990 |
| xrapm · v10 side features | 13.707 | 13.616 | 13.887 | 0.5817 | 12.975 |
| sdv · common | 13.816 | 13.683 | 14.078 | 0.5844 | 13.041 |
| sdv · v10 side features | 13.786 | 13.646 | 14.063 | 0.5836 | 13.009 |
| core6 + xrapm · common | 13.720 | 13.625 | 13.908 | 0.5813 | 12.985 |
| core6 + xrapm · v10 side features | 13.706 | 13.604 | 13.908 | 0.5812 | 12.961 |
| core6 + sdv · common | 13.779 | 13.651 | 14.033 | 0.5830 | 13.019 |
| core6 + sdv · v10 side features | 13.753 | 13.616 | 14.024 | 0.5823 | 12.981 |
| xrapm + sdv · common | 13.717 | 13.619 | 13.912 | 0.5809 | 12.977 |
| xrapm + sdv · v10 side features | 13.702 | 13.597 | 13.911 | 0.5808 | 12.955 |
| core6 + xrapm + sdv · common | 13.723 | 13.619 | 13.928 | 0.5811 | 12.981 |
| core6 + xrapm + sdv · v10 side features | 13.706 | 13.595 | 13.925 | 0.5808 | 12.953 |

v10 is the last row, 25/50/25 with side features.

| Contrast | Stress difference [95% week interval] | Development difference |
| --- | --- | --- |
| core6+xrapm+sdv (common) − core6 (common) | -0.072 [-0.103, -0.040] | -0.062 [-0.099, -0.024] |
| core6+xrapm+sdv (common) − xrapm (common) | +0.005 [-0.019, +0.030] | -0.009 [-0.042, +0.022] |
| core6+xrapm+sdv (side) − core6+sdv (side) | -0.047 [-0.074, -0.021] | -0.028 [-0.061, +0.007] |
| core6+xrapm+sdv (side) − core6+xrapm+sdv (common) | -0.017 [-0.039, +0.005] | -0.027 [-0.065, +0.009] |
| core6+xrapm+sdv (side) − core6+xrapm (side) | +0.000 [-0.013, +0.014] | -0.008 [-0.025, +0.009] |
| core6+xrapm+sdv (side) − xrapm+sdv (side) | +0.004 [-0.007, +0.013] | -0.002 [-0.014, +0.010] |
| sdv (common) − core6 (common) | +0.021 [-0.029, +0.073] | -0.002 [-0.055, +0.053] |
| v3_xspm_actual (common) − xrapm_no_xspm (common) | +0.118 [+0.064, +0.171] | +0.042 [-0.019, +0.101] |
| xrapm (common) − core6 (common) | -0.077 [-0.128, -0.026] | -0.053 [-0.115, +0.011] |

## Main effects and interactions

Shapley change in RMSE over the full factorial of the three families and the side features.
The base cell is context with no rating, so every family's main effect is large and the
positive pairwise terms mean the two parts largely **carry the same information**.

| Part | Development | Stress |
| --- | ---: | ---: |
| core6 | -0.232 | -0.293 |
| sdv | -0.235 | -0.284 |
| side features | -0.127 | -0.204 |
| xrapm | -0.270 | -0.356 |

| Pair | Development | Stress |
| --- | ---: | ---: |
| core6+sdv | +0.284 | +0.327 |
| core6+side features | +0.091 | +0.182 |
| core6+xrapm | +0.299 | +0.362 |
| sdv+side features | +0.096 | +0.181 |
| xrapm+sdv | +0.290 | +0.339 |
| xrapm+side features | +0.112 | +0.196 |

Data against method: SDV is the external **data** addition; xRAPM/xSPM and the side features
are **method** changes; Core6 is the replica information. Minutes are fixed here and were
measured in #767.

## Subgroups (stress)

| Subgroup | Games | v10 RMSE | v10 signal − Core6 (common) | v10 signal − xRAPM (common) |
| --- | ---: | ---: | --- | --- |
| after 60 games | 989 | 13.495 | -0.065 [-0.119, -0.005] | +0.028 [-0.021, +0.080] |
| either back to back | 1115 | 14.044 | -0.062 [-0.109, -0.014] | +0.013 [-0.030, +0.056] |
| first 20 games | 887 | 12.714 | -0.185 [-0.234, -0.129] | +0.035 [-0.004, +0.071] |
| top quartile absent minutes | 920 | 13.950 | -0.078 [-0.140, -0.016] | +0.003 [-0.060, +0.067] |

## Player scorecard (2022-23 to 2025-26 possessions)

| Ratings | All | 2+ rookies | 5+ moved | 3+ role change | 2+ aged 33+ | New lineup | Stability |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| core6 | 119.181 | 118.798 | 119.083 | 119.088 | 119.675 | 119.130 | 0.88 |
| xrapm | 119.182 | 118.799 | 119.089 | 119.084 | 119.664 | 119.129 | 0.90 |
| xspm | 119.223 | 118.842 | 119.138 | 119.109 | 119.698 | 119.173 | 0.89 |
| sdv | 119.198 | 118.818 | 119.096 | 119.098 | 119.688 | 119.142 | 0.87 |
| v10 blend | 119.178 | 118.790 | 119.080 | 119.076 | 119.668 | 119.123 | 0.90 |

| Contrast | All [95% week interval] |
| --- | --- |
| sdv − core6 | +0.0172 [+0.0119, +0.0227] |
| v10 blend − core6 | -0.0029 [-0.0072, +0.0015] |
| xrapm − core6 | +0.0013 [-0.0050, +0.0077] |
| xspm − xrapm | +0.0411 [+0.0321, +0.0501] |

Player maps exclude v10's team effects. The xSPM map is a total split evenly between offence
and defence.

## Reading

- BIL xRAPM alone, on the common head, scores 13.717; all of v10 scores 13.706.
- Adding Core6 to xRAPM + SDV does not help on stress
  (13.702 without it). This is a finding on exposed data, not a
  reason to drop it from the frozen reference.
- Intervals are nominal.
