# M9.6 DARKO / DPM Validation v2: Corrected Development Folds & Daily Margin Calibration

**Issue:** `#305` (follow-up to `#45`, `#297`–`#300`)  
**PR / Branch:** `#310` (`codex/305-darko-benchmark`)  
**Machine-readable outputs:**
- **v1 baseline & reproduction (`df2665d`):** `data/processed/darko/m9_dpm_validation_v1.json` (reproduced bit-for-bit on `df2665d` in `550.06s`, excluding runtime/peak memory)
- **v2 corrected replay (`21413c4`):** `data/processed/darko/m9_dpm_validation_v2.json` (`863.06s`, peak `3,448.9 MiB`)

> **Scientific Integrity & Provenance Disclosure (`#305`):**
> - **Zero DARKO/EPM label training (`ADR-0001`):** Zero published DARKO or EPM ratings were used in training, feature selection, hyperparameter tuning, or calibration.
> - **2023–25 Gold (`2,455` regular-season games):** **Previously inspected**, including the M9.3 aging ablation (`run_skills_benchmark.py`, which evaluated aging vs. no-aging on `2023-10-01`–`2025-07-01` and selected `params_no_age` for M9.4–M9.6) and the M9.5 v1 benchmark.
> - **2025–26 Silver (`1,225` regular-season games):** **Development-exposed** (`ADR-0051`; `#166` silver pin `issue-166-silver-v1-rows`; `#42` confirmatory box-only verdict unchanged).

---

## 1. What Changed Between v1 and v2

1. **Eligible per-fold Kalman parents:** Instead of reusing the June 2023 Kalman parameters inside the 2021–22 and 2022–23 development folds, `_development_folds()` fits `fit_kalman_params()` strictly on the completed earlier seasons (`2018–20` for fold `2021`, `2018–21` for fold `2022`).
2. **Actual last-game cutoffs & pandemic-shifted season dates:** Each fold origin and season-end snapshot is derived from `max(game_date) + 1 day` rather than hardcoded July 1 dates, and matched to the exact dated `#28` `contiguous@<cutoff>` RAPM target.
3. **Future-roster invariance:** `fit_dpm_as_of()` excludes future-only player IDs from published `DPMSnapshot` ratings and assigns unobserved players the common `"__cold__"` prior for possession scoring, so appending later games or debutants cannot alter earlier published ratings or their eligible player universe.
4. **Walk-forward daily margin head:** Fits the standalone pre-2023 OLS margin head `(a, b, sigma)` on daily walk-forward DARKO DPM ratings across the same `2,460` pre-2023 regular-season games (`2021–23`), and compares **daily**, **block**, and **shared `#39`** calibration heads with identical outer ratings, minutes, and pace.

### Archived Cutoffs & Source Digests (`m9_dpm_validation_v2.json`)

| Artifact / Origin | Value / SHA-256 |
| --- | --- |
| Fold `2021` (2021–22) | `last_training_game = 2021-07-20`, `train_target_origin = contiguous@2021-07-21`, `validation_target_origin = contiguous@2022-06-17` |
| Fold `2022` (2022–23) | `last_training_game = 2022-06-16`, `train_target_origin = contiguous@2022-06-17`, `validation_target_origin = contiguous@2023-06-13` |
| Season-end snapshots | `2018: 2019-06-14`, `2019: 2020-10-12`, `2020: 2021-07-21`, `2021: 2022-06-17`, `2022: 2023-06-13` |
| Final pre-2023 Box DPM origin | `contiguous@2023-06-13` (`dev_cutoff = 2023-07-01`, `2,276` player-season rows) |
| `m9_skills_benchmark_v1.json` | `b463cbece9928035db75d4622343fea77740510b1ad8591a08557258ed43158f` |
| `targets.csv` (`issue-28-v1`) | `40cc6c2ce4dd6d869842eb337c5826da48315fc87005d84121bc36af63a37dd6` |
| `player_age.parquet` (`v2-2026-11-29`) | `0bdae03bcf8c40354e3bda6b8946b74a0f2d74fdd2674e3667fcfbf0ca80e88a` |

---

## 2. v1 Reproduction & Development Selection Changes

Re-running commit `df2665d` reproduced `m9_dpm_validation_v1.json` **bit-for-bit** on every development score, outer metric, contrast, and diagnostic (excluding runtime/peak memory).

### 2.1 Box DPM & On-Court Selection (v1 vs. v2)

| Selection Stage | v1 (`df2665d`) | v2 (`21413c4`, corrected folds) | Changed? |
| --- | --- | --- | :---: |
| Best Ridge | `ridge_a100` (Total RMSE `1.7675`) | `ridge_a50` (Total RMSE `1.7284`) | Yes (runner-up) |
| Best Blend | `blend_best` (Total RMSE `1.6756`) | `blend_best` (Total RMSE `1.6230`) | No |
| **Selected Box DPM** | **`gbdt_i150`** (Total RMSE `1.6523`) | **`gbdt_i150`** (Total RMSE `1.5998`) | **No** |
| **Selected Temporal Decay** | **`H365`** (`14,076.9022` dev poss MSE) | **`H730`** (`14,076.4731` dev poss MSE; `H365` was `14,076.5081`) | **Yes (`H365 → H730`)** |
| **Selected Ridge Penalties** | **`(6000, 12000)`** | **`(6000, 12000)`** | **No** |

Correcting the development folds preserved `gbdt_i150` and `(6000, 12000)` but shifted the winning on-court exponential half-life from **`H365`** to **`H730`** (by `-0.0350` pre-2023 dev possession MSE).

### 2.2 Pre-2023 Margin Calibration Heads (`2,460` Games)

| Margin Head | Intercept `a` | Slope `b` | Residual `sigma` | Notes |
| --- | ---: | ---: | ---: | --- |
| `darko_dpm_block_calib` (v2 block) | `2.0062` | `0.8428` | `13.5095` | Trained on coarse pre-2023 block snapshots |
| **`darko_dpm_daily` (v2 daily)** | **`2.0198`** | **`0.8690`** | **`13.4619`** | Trained on walk-forward daily pre-2023 ratings |
| `darko_dpm_ei_calib` (shared `#39`) | `2.0208` | `0.9504` | `13.5405` | Frozen `#39` EI calibration head |

---

## 3. Outer Evaluation Results (Matched Ratings, Minutes, and Pace)

### 3.1 2023–25 Gold (`previously inspected`, `2,455` Games / `418,479` Possessions)

#### Possession-Level Prediction (`pts²/100`)
| Model | Regular Poss MSE | Delta vs `ei_daily` | Game-Cluster 95% CI |
| --- | ---: | ---: | ---: |
| **`darko_dpm_daily` (v2 `H730`)** | **14,256.1881** | **`-1.5784`** | **`[-2.9250, -0.2643]`** |
| `ei_daily` (frozen incumbent) | 14,257.7665 | `0.0000` | — |
| `darko_box_dpm` (Box DPM only) | 14,265.9149 | `+8.1484` | — |

*(v1 `H365` was `14,256.1535`, delta `-1.6130 [-2.8452, -0.3655]`.)*

#### Team-Game Outcomes & Calibration
| Arm | Margin RMSE | Win Log Loss | Brier | Calib Intercept | Calib Slope |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`darko_dpm_ei_calib`** (shared `#39`) | **14.0278** | **0.60549** | **0.20949** | `-0.0733` | `1.1750` |
| **`darko_dpm_daily`** (daily pre-2023) | **14.0610** | **0.60747** | **0.21018** | `-0.0999` | `1.2817` |
| `darko_dpm_block_calib` (block pre-2023) | 14.0765 | 0.60841 | 0.21051 | `-0.1074` | `1.3278` |
| `ei_daily` (frozen incumbent) | 14.0908 | 0.60822 | 0.21053 | `-0.0907` | `1.2521` |
| `team_daily` (frozen `#39` team ridge) | 14.0913 | 0.60970 | 0.21131 | `-0.0830` | `1.1647` |
| `darko_box_dpm` | 14.6588 | 0.63688 | 0.22293 | `-0.2374` | `1.8328` |
| `hca` | 15.7346 | 0.68971 | 0.24828 | `+0.1670` | `0.0369` |

#### Paired Contrasts (2023–25 Gold)
| Contrast | Margin RMSE Delta (Game / Week 95% CI) | Win Log Loss Delta (Game / Week 95% CI) |
| --- | --- | --- |
| **`daily` head − `block` head** | **`-0.0154`** (`[-0.0223, -0.0088]` / `[-0.0220, -0.0084]`) | **`-0.00094`** (`[-0.00133, -0.00053]` / `[-0.00130, -0.00058]`) |
| `daily` head − shared `#39` head | `+0.0332` (`[+0.0123, +0.0547]` / `[+0.0110, +0.0546]`) | `+0.00198` (`[+0.00092, +0.00298]` / `[+0.00104, +0.00294]`) |
| `darko_dpm_daily` − `ei_daily` | `-0.0298` (`[-0.0798, +0.0184]` / `[-0.0791, +0.0215]`) | `-0.00075` (`[-0.00349, +0.00204]` / `[-0.00358, +0.00195]`) |
| **`darko_dpm_ei_calib` − `ei_daily`** | **`-0.0630`** (`[-0.1170, -0.0097]` / `[-0.1178, -0.0059]`) | `-0.00273` (`[-0.00581, +0.00037]` / `[-0.00568, +0.00035]`) |
| `darko_dpm_daily` − `darko_box_dpm` | `-0.5978` (`[-0.7158, -0.4847]` / `[-0.7073, -0.4911]`) | `-0.02941` (`[-0.03531, -0.02318]` / `[-0.03503, -0.02362]`) |

---

### 3.2 2025–26 Silver (`development_exposed`, `1,225` Games / `210,318` Possessions)

#### Possession-Level Prediction (`pts²/100`)
| Model | Regular Poss MSE | Delta vs `ei_daily` | Game-Cluster 95% CI |
| --- | ---: | ---: | ---: |
| **`darko_dpm_daily` (v2 `H730`)** | **14,283.7622** | **`-2.1423`** | **`[-4.0690, -0.1731]`** |
| `ei_daily` (`#166` daily on-court) | 14,285.9045 | `0.0000` | — |
| `darko_box_dpm` (Box DPM only) | 14,296.0698 | `+10.1653` | — |

*(v1 `H365` was `14,284.3586`, delta `-1.5459 [-3.4937, +0.3756]`. With `H730`, the 2025–26 possession advantage is now statistically significant at 95%.)*

#### Team-Game Outcomes & Calibration
| Arm | Margin RMSE | Win Log Loss | Brier | Calib Intercept | Calib Slope |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`darko_dpm_ei_calib`** (shared `#39`) | **14.6771** | **0.60516** | **0.20860** | `-0.0407` | `1.2236` |
| **`darko_dpm_daily`** (daily pre-2023) | **14.7287** | **0.60728** | **0.20947** | `-0.0684` | `1.3351` |
| `darko_dpm_block_calib` (block pre-2023) | 14.7492 | 0.60828 | 0.20989 | `-0.0763` | `1.3833` |
| `ei_daily` (`#166` daily on-court) | 14.7591 | 0.61144 | 0.21125 | `-0.0472` | `1.2267` |
| `team_daily` | 14.5440 | 0.59477 | 0.20365 | `-0.0477` | `1.2591` |
| `darko_box_dpm` | 15.4678 | 0.63851 | 0.22362 | `-0.2938` | `2.2407` |
| `hca` | 16.4301 | 0.68727 | 0.24707 | `+0.2065` | `0.0495` |

#### Paired Contrasts (2025–26 Silver)
| Contrast | Margin RMSE Delta (Game / Week 95% CI) | Win Log Loss Delta (Game / Week 95% CI) |
| --- | --- | --- |
| **`daily` head − `block` head** | **`-0.0205`** (`[-0.0297, -0.0106]` / `[-0.0339, -0.0058]`) | **`-0.00100`** (`[-0.00154, -0.00041]` / `[-0.00171, -0.00023]`) |
| `daily` head − shared `#39` head | `+0.0516` (`[+0.0206, +0.0800]` / `[+0.0073, +0.0929]`) | `+0.00212` (`[+0.00057, +0.00354]` / `[+0.00007, +0.00389]`) |
| `darko_dpm_daily` − `ei_daily` | `-0.0304` (`[-0.1118, +0.0462]` / `[-0.1054, +0.0478]`) | `-0.00416` (`[-0.00858, +0.00040]` / **`[-0.00788, -0.00046]`**) |
| **`darko_dpm_ei_calib` − `ei_daily`** | **`-0.0820`** (`[-0.1629, -0.0027]` / `[-0.1731, +0.0118]`) | **`-0.00628`** (`[-0.01087, -0.00165]` / `[-0.01010, -0.00208]`) |
| `darko_dpm_daily` − `darko_box_dpm` | `-0.7391` (`[-0.9125, -0.5487]` / `[-0.9618, -0.5037]`) | `-0.03123` (`[-0.04075, -0.02100]` / `[-0.04221, -0.01874]`) |

---

## 4. Conclusions & Baseline Decision (`#305`)

1. **Clean replay strengthens the DARKO/DPM benchmark.** Fixing per-fold Kalman parent dating and pandemic season cutoffs shifted the selected on-court half-life from `H365` to **`H730`** (`gbdt_i150` + `(6000, 12000)` unchanged). Under `H730`, `darko_dpm_daily` beats frozen `ei_daily` on out-of-sample possession MSE on **both** 2023–25 (`-1.5784`, 95% CI `< 0`) and 2025–26 (`-2.1423`, 95% CI `< 0`), and improves matched-calibration (`#39`) margin RMSE and log loss on both cohorts (`-0.0630` / `-0.0820` RMSE).
2. **Walk-forward daily calibration is a measurable improvement over block calibration.** On identical ratings, minutes, and pace, the daily pre-2023 head statistically significantly beats the block head on both RMSE (`-0.0154` / `-0.0205`) and log loss (`-0.00094` / `-0.00100`), with every game-cluster and week-cluster 95% CI strictly below zero. Retain the daily head for standalone DARKO calibration.
3. **Why the shared `#39` head still leads on outer margins:** Even on daily pre-2023 games (`2021–23`), DARKO's OLS slope (`b = 0.8690`) remains flatter than `#39`'s multi-season slope (`b = 0.9504`), leaving outer logistic calibration slopes at `1.2817` (2023–25) and `1.3351` (2025–26) vs. `1.1750` and `1.2236` under the shared `#39` head. Future DARKO experiments (`#306`–`#309`) should report both the standalone daily head and the matched `#39` head against this `m9-darko-dpm-validation-v2` baseline.
