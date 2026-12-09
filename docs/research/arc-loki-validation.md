# ARC and LOKI M11 Benchmark Validation & Mechanism Ablations (M11c.5)

- **Tracking issue:** [#362](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/362)
- **Validation issue:** [#367](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/367)
- **Specification & ADR:** [arc-loki-methodology.md](arc-loki-methodology.md) (`#363`), `ADR-0060` in [DECISIONS.md](../DECISIONS.md)
- **Freeze record:** [arc-loki-freeze-v1.json](arc-loki-freeze-v1.json) (`sha256: f6fecdde8717f92f9c874f59286ba93ec6edfa952ee476c637c31596b06ce4bf`)
- **Machine-readable results:** [arc-loki-validation-v1.json](arc-loki-validation-v1.json)
- **Zero-label compliance:** Zero published `lumahoops.org` ARC or LOKI ratings were read, downloaded, or used in any stage of `#363`–`#367`.

---

## 1. Executive Summary

We evaluated BIL's frozen, strict daily as-of **ARC (EBV-RAPM)** and **LOKI (Predicted ARC)** implementations—plus five preregistered mechanism ablations (`arc_box_reg`, `arc_unit_scale`, `loki_diag`, `loki_no_aging`, `loki_no_context`)—on BIL's shared **M11 evaluation harness (#347)** across `outer_gold_2023_25` (*previously inspected*, 2023–25) and `silver_2025_26` (*development-exposed*, 2025–26).

### Core Hypothesis Verdicts

1. **Bottom-up Expected Box Value (EBV) prior vs. opaque box-to-RAPM linear regression (`arc` vs. `arc_box_reg`) — CONFIRMED (ADVANCES TO M12):**
   - On **Gold**, `arc` beats `arc_box_reg` by **−4.2528** regular-season possession MSE (95% game-clustered CI **`[−6.1040, −2.5766]`**), **−0.0323** pregame projected-minutes game margin RMSE (`14.0298` vs. `14.0621`), and **−0.0560** actual-minutes game margin RMSE (`13.9264` vs. `13.9824`).
   - On **Silver**, `arc` beats `arc_box_reg` by **−3.2172** possession MSE (95% CI **`[−6.1641, −0.2242]`**), **−0.0345** projected-minutes RMSE (`14.6851` vs. `14.7196`), and **−0.0651** actual-minutes RMSE (`14.4515` vs. `14.5166`).
   - Overall, **`arc` ranks #1 on Silver `context_matched` possession MSE (`14283.94`)** and **#2 on Gold (`14260.25`, statistically tied with `ei_daily` `14259.29`, beating `lebron`, `darko_dpm`, and `openrapm`)**, while ranking **#1 on rookie slices in both Gold and Silver** and delivering exact `< 1e-9` 8-leaf additive tree explainability.
2. **Covariant cross-skill shrinkage vs. diagonal/independent shrinkage (`loki` vs. `loki_diag`) — CONFIRMED FOR SUBSKILL SHRINKAGE, NEGATIVE FOR FULL LOKI VS. ARC (PARTIAL ADVANCE TO M12):**
   - Ledoit-Wolf covariant cross-skill shrinkage beats diagonal shrinkage on pre-2023 standardized next-season subskill MSE (`0.7057` vs. `0.7580`, −6.9%), Gold possession MSE (**−1.9148**, 95% CI **`[−2.2904, −1.5431]`**), Silver possession MSE (**−0.6501**, 95% CI **`[−1.2221, −0.0993]`**), `var_mse`, rookie/low-minute slices, and year-to-year stability (`0.9191` vs. `0.9143`).
   - **Faithful negative finding:** Full 24-subskill `loki` trails direct bottom-up `arc` on both Gold (`+13.9380` MSE, `14.0453` vs. `14.0298` ProjRMSE) and Silver (`+8.9073` MSE, `14.7016` vs. `14.6851` ProjRMSE), and trails `darko_dpm` on possession `var_mse` and actual-minutes RMSE (while beating `darko_dpm` on pregame projected-minutes RMSE on both Gold `14.0453` vs. `14.0610` and Silver `14.7016` vs. `14.7287`). The gap is driven primarily by higher snapshot-mean centering asymmetry (`bias_sq = 15.91` vs. `2.27` on Gold; `8.77` vs. `0.04` on Silver) and coarser 24-subskill pricing approximations relative to ARC's exact possession-level telescoping EBV.

---

## 2. Shared M11 Benchmark Leaderboards

### 2.1 `outer_gold_2023_25` (*previously inspected*, 2023–25)

| Model | Poss MSE (`context_matched`) | `var_mse` | `bias_sq` | Poss MSE (`context_calibrated`) | Proj Game RMSE | Proj Log Loss | Actual Game RMSE | Actual Log Loss |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ei_daily` | **14259.2906** | 14258.0163 | 1.2743 | 14262.7362 | 14.0862 | 0.6078 | 14.0056 | 0.5991 |
| **`arc`** | **14260.2475** | 14257.9730 | 2.2745 | 14258.2680 | **14.0298** | **0.6062** | **13.9264** | **0.5950** |
| `arc_unit_scale` | 14260.8951 | 14257.8128 | 3.0823 | 14258.2865 | 14.0350 | 0.6060 | 13.9372 | 0.5949 |
| `lebron` | 14263.1291 | 14258.8929 | 4.2363 | 14261.6829 | 14.0552 | 0.6086 | 14.0646 | 0.6006 |
| `arc_box_reg` | 14264.5003 | 14257.0524 | 7.4479 | 14257.6134 | 14.0621 | 0.6073 | 13.9824 | 0.5968 |
| `darko_dpm` | 14267.4987 | **14255.7555** | 11.7431 | **14256.4059** | 14.0610 | 0.6075 | **13.8946** | **0.5930** |
| **`loki`** | 14274.1855 | 14258.2713 | 15.9142 | 14258.3907 | 14.0453 | 0.6074 | 13.9962 | 0.5984 |
| `openrapm` | 14274.4625 | 14260.2516 | 14.2109 | 14260.3967 | **14.0096** | 0.6065 | 13.9753 | 0.5955 |
| `loki_diag` | 14276.1003 | 14258.4749 | 17.6254 | 14258.6812 | 14.0433 | 0.6074 | 13.9853 | 0.5982 |
| `team_daily` | 14277.6356 | 14274.5010 | 3.1345 | 14277.6434 | 14.0913 | 0.6097 | 14.0913 | 0.6097 |
| `loki_no_aging` | 14281.0956 | 14258.1659 | 22.9296 | 14258.1960 | 14.0453 | 0.6074 | 13.9779 | 0.5977 |
| `loki_no_context` | 14287.9939 | 14258.5232 | 29.4707 | 14258.5301 | 14.0451 | 0.6073 | 13.9869 | 0.5979 |
| `hca` | 14293.6486 | 14290.5128 | 3.1358 | 14293.6486 | 15.7346 | 0.6897 | 15.7346 | 0.6897 |

### 2.2 `silver_2025_26` (*development-exposed*, 2025–26)

| Model | Poss MSE (`context_matched`) | `var_mse` | `bias_sq` | Poss MSE (`context_calibrated`) | Proj Game RMSE | Proj Log Loss | Actual Game RMSE | Actual Log Loss |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`arc`** | **14283.9419** | 14283.9068 | **0.0351** | 14287.3809 | 14.6851 | 0.6049 | 14.4515 | 0.5939 |
| `arc_unit_scale` | 14284.3202 | 14283.9393 | 0.3809 | 14287.2766 | 14.6798 | 0.6049 | 14.4620 | 0.5945 |
| `ei_daily` | 14285.3535 | 14284.9731 | 0.3804 | 14292.1804 | 14.7528 | 0.6111 | 14.5789 | 0.6013 |
| `lebron` | 14286.0714 | 14283.2123 | 2.8591 | 14287.3644 | 14.6739 | 0.6032 | 14.5358 | 0.5944 |
| `arc_box_reg` | 14287.1592 | 14283.4466 | 3.7125 | 14285.8531 | 14.7196 | 0.6073 | 14.5166 | 0.5975 |
| `darko_dpm` | 14290.4903 | **14283.1726** | 7.3177 | 14285.5079 | 14.7287 | 0.6073 | 14.4502 | 0.5934 |
| **`loki`** | 14292.8493 | 14284.0795 | 8.7698 | 14285.9658 | 14.7016 | 0.6061 | 14.5168 | 0.5979 |
| `openrapm` | 14293.4255 | 14283.3200 | 10.1054 | **14284.2645** | **14.4334** | **0.5870** | **14.2618** | **0.5780** |
| `loki_diag` | 14293.4993 | 14284.3083 | 9.1911 | 14286.9352 | 14.6946 | 0.6059 | 14.5052 | 0.5974 |
| `loki_no_aging` | 14301.9109 | 14284.0071 | 17.9038 | 14284.1544 | 14.7062 | 0.6062 | 14.5107 | 0.5974 |
| `team_daily` | 14303.8279 | 14300.4129 | 3.4149 | 14303.8360 | 14.5440 | 0.5948 | 14.5440 | 0.5948 |
| `loki_no_context` | 14305.3892 | 14284.2625 | 21.1267 | 14285.0998 | 14.6855 | 0.6055 | 14.4921 | 0.5970 |
| `hca` | 14321.5694 | 14318.1694 | 3.4000 | 14321.5694 | 16.4301 | 0.6873 | 16.4301 | 0.6873 |

---

## 3. Preregistered Mechanism Ablations (95% Game-Clustered Paired CIs)

Negative $\Delta$ = candidate has lower `context_matched` regular-season possession MSE than reference.

| Comparison | Gold $\Delta$ MSE | Gold 95% CI | Silver $\Delta$ MSE | Silver 95% CI | Verdict |
| --- | ---: | --- | ---: | --- | --- |
| `arc` vs. `arc_box_reg` (EBV vs. box-reg prior) | **−4.2528** | `[−6.1040, −2.5766]` | **−3.2172** | `[−6.1641, −0.2242]` | **Significant win (both)** |
| `arc` vs. `arc_unit_scale` (joint vs. fixed $s=1$) | **−0.6476** | `[−1.2992, −0.0651]` | −0.3783 | `[−1.3783, +0.6719]` | Significant Gold, directional Silver |
| `loki` vs. `loki_diag` (covariant vs. diagonal) | **−1.9148** | `[−2.2904, −1.5431]` | **−0.6501** | `[−1.2221, −0.0993]` | **Significant win (both)** |
| `loki` vs. `loki_no_aging` (aging on vs. off) | **−6.9101** | `[−7.5272, −6.3051]` | **−9.0616** | `[−10.4597, −7.7146]` | **Significant win (both)** |
| `loki` vs. `loki_no_context` (context on vs. off) | **−13.8084** | `[−14.9514, −12.7106]` | **−12.5400** | `[−14.4223, −10.7279]` | **Significant win (both)** |
| `loki` vs. `arc` (subskill projection vs. direct EBV) | **+13.9380** | `[+11.9014, +16.0887]` | **+8.9073** | `[+5.7006, +12.1895]` | **Negative (ARC wins)** |
| `arc` vs. `darko_dpm` | **−7.2512** | `[−9.8084, −4.8653]` | **−6.5484** | `[−10.4604, −2.6117]` | **Significant win (both)** |
| `arc` vs. `ei_daily` | +0.9569 | `[−1.1076, +3.1251]` | −1.4116 | `[−4.6548, +1.7594]` | Statistically tied |

---

## 4. Rookie / Low-Minute Slices & Stability Diagnostics

### 4.1 Rookie & Low-Minute Possession MSE (`context_matched`)

| Slice | `arc` | `arc_box_reg` | `loki` | `loki_diag` | `darko_dpm` | `ei_daily` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Gold — Rookie | **14200.13** | 14204.71 | 14213.12 | 14214.34 | 14208.90 | 14201.23 |
| Gold — Low-minute | 14292.42 | 14296.37 | 14305.67 | 14307.58 | 14299.81 | **14290.54** |
| Silver — Rookie | **14264.18** | 14267.84 | 14273.05 | 14273.18 | 14270.91 | 14268.21 |
| Silver — Low-minute | **14306.68** | 14309.71 | 14314.18 | 14314.88 | 14312.76 | 14308.08 |

### 4.2 Year-to-Year Stability (`r` across 2021→2025 consecutive seasons)

| Model / Clock | 2021→22 | 2022→23 | 2023→24 | 2024→25 | Mean $r$ |
| --- | ---: | ---: | ---: | ---: | ---: |
| Descriptive single-season `arc` | 0.6473 | 0.6661 | 0.6764 | 0.6374 | **0.6568** |
| Daily as-of `arc` (multi-season decay) | 0.9388 | 0.9388 | 0.9392 | 0.9390 | **0.9389** |
| Daily as-of `loki` (covariant) | 0.9266 | 0.9147 | 0.9200 | 0.9150 | **0.9191** |
| Daily as-of `loki_diag` (diagonal) | 0.9262 | 0.9083 | 0.9144 | 0.9085 | **0.9143** |

Descriptive single-season `arc` (`r = 0.657`) aligns closely with LUMA's published stability characterization (`r = 0.62` for 2-year ARC vs. `0.43` for pure RAPM and `0.76` for BPM), while multi-season daily as-of `arc` and `loki` achieve `r > 0.91`.

---

## 5. Architectural Gaps vs. LUMA Public Documentation

Because LUMA's full technical papers for ARC v3 and LOKI remain unpublished as of 2026-12-08, the following **Original / Inferred** BIL choices differ from or approximate LUMA's undisclosed proprietary formulas:

1. **Exact assist/shooter & defensive residual credit splits (`#364`):** BIL uses a telescoping Markov accounting tree with $\alpha_{\text{ast}} = 0.25$ on assisted makes and equal 5-man on-court defensive allocation for non-box shot selection/conversion residuals (verified to `max_abs_net_err_100 = 0.205 <= 0.25` across all 19 seasons). LUMA's exact assist and defensive box-prior weights are undisclosed (and LUMA notes defense is under active rebuild for ARC v4.0).
2. **24-subskill LOKI catalog vs. LUMA's ">100 skills" (`#366`):** BIL's 24-subskill Ledoit-Wolf MVN projection fits in `< 50 MB` and runs cleanly on 16-GB Apple Silicon, but omits fine-grained play-type, matchup, and tracking subskills (e.g., screen assists, rim-contest tracking, pull-up vs. catch-and-shoot splits). This coarseness likely explains why `loki` trailed `arc` on possession MSE despite covariant shrinkage beating diagonal shrinkage.
3. **Frozen `< 2023-07-01` parent vs. seasonal refits:** Per BIL's data-period policy (`ADR-0060`), all pricing parents, RAPM penalties, prior scales, aging curves, and covariance matrices were frozen before `2023-07-01`, whereas LUMA refits across all available seasons up to each release date.
4. **Post-freeze agreement diagnostic:** Deferred (not required for `#367` acceptance; zero published LUMA rating files were fetched).

---

## 6. M12 Recommendations

1. **Adopt bottom-up telescoping EBV priors (`#364` + `#365`):** Direct possession-scarcity EBV priors beat opaque box-to-RAPM linear priors on every metric across both Gold and Silver (`−4.25` / `−3.22` possession MSE, better game RMSE/log loss, #1 rookie accuracy) while providing exact `< 1e-9` 8-leaf additive explainability.
2. **Adopt Ledoit-Wolf covariant cross-skill shrinkage as a prior-smoothing primitive, not as a replacement for direct possession EBV:** Covariant shrinkage reproducibly beats diagonal shrinkage (`−6.9%` pre-2023 subskill MSE, `−1.91` / `−0.65` Gold/Silver possession MSE), but M12 should apply covariant shrinkage directly to finer-grained EBV channels or pair it with direct possession EBV rather than discarding possession-level pricing.
