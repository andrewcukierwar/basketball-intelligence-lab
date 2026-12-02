# 2025–26 Silver-Tier Daily On-Court Expected Impact Replay (#166)

- **Date:** 2026-12-01
- **Issue:** [#166](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/166) (unblocked under **ADR-0051**)
- **Evidence class:** Retrospective development comparison (`development_exposed`, `silver` tier). Preserves `#42`'s box-only confirmatory holdout verdict unchanged.
- **Runner:** `src/bil/models/ei_2025_silver_replay.py`
- **Artifacts:** `data/processed/2025-26/issue-166-silver-v1` (pilot manifest SHA-256 `93ebe4d0...`), `data/processed/2025-26/issue-166-silver-v1-rows` (row manifest SHA-256 `93ea5e2e...`), `data/processed/expected_impact/issue-166-silver-v1/results.json`.

## 1. 2025–26 Silver Possession & RAPM Row Build

Built from `data/raw/2025-26/issue-133-r3-v1` using `bil.data.pilot build --event-source v3r4 --conditional-v3 --control-ownership --same-clock-rule --free-throw-miss-rule`:

| Split | Accepted / Expected | Coverage | Quarantined | Hard checks (`pilot check`) |
| --- | --- | --- | --- | --- |
| Regular season | `1,221 / 1,230` | **99.27%** (exceeds ADR-0051 `≥ 95%` silver floor) | `9` | **28 / 28 passed** |
| Playoffs | `84 / 85` | **98.82%** | `1` | **28 / 28 passed** |

Canonical RAPM row set (`bil.data.rapm_rows`): **223,996** eligible stable-lineup rows (`210,318` regular-season rows scored across `1,221` games; `262,383` total possessions across `1,315` games).

## 2. Daily On-Court EI Replay Results (`development_exposed`)

Using the frozen `#30` SPM fit, `#36` W2 penalties (`8,000 / 8,000`), and `#39` minutes/pace/calibration/team-ridge settings across `208` daily cutoffs (`74.65 s` runtime, `2,322 MiB` peak RSS):

### Possession Outcomes (2025–26 Regular Season, `n = 210,318` possessions, `1,221` games)

| Arm | Possession MSE | ΔMSE vs. comparator (`95%` game-cluster CI) |
| --- | ---: | --- |
| **`ei_daily_on_court`** | **14,285.90** | — |
| `ei_daily_box` (daily box, Oct 1 on-court) | 14,292.55 | `−6.6445 [−8.4810, −4.8764]` |
| `ei_stale_opening` (Oct 1 box + on-court) | 14,295.50 | `−9.5933 [−12.1666, −7.2463]` |

### Pregame Team Outcomes (2025–26 Regular Season, `n = 1,225` games, `25` weeks)

| Arm | Margin RMSE | Win Log Loss | Brier | Accuracy | Calib Slope |
| --- | ---: | ---: | ---: | ---: | ---: |
| `team_daily` | 14.5440 | 0.59477 | 0.20365 | 69.80% | 1.2591 |
| **`ei_daily_on_court`** | **14.7591** | **0.61144** | **0.21125** | **67.92%** | **1.2267** |
| `ei_daily_box` | 15.2733 | 0.63601 | 0.22261 | 63.43% | 1.0802 |
| `ei_stale_opening` | 15.3743 | 0.63983 | 0.22440 | 62.69% | 1.0434 |
| `hca` | 16.4301 | 0.68727 | 0.24707 | 55.43% | 0.0495 |

### Paired Contrasts (2025–26 Regular Season)

| Contrast | ΔRMSE (`week 95% CI`) | ΔLog Loss (`week 95% CI`) |
| --- | --- | --- |
| `ei_daily_on_court − ei_daily_box` | **`−0.5142 [−0.7075, −0.3344]`** | **`−0.02457 [−0.03278, −0.01637]`** |
| `ei_daily_on_court − ei_stale_opening` | **`−0.6152 [−0.8197, −0.4145]`** | **`−0.02839 [−0.03728, −0.01924]`** |
| `ei_daily_on_court − hca` | **`−1.6710 [−2.1333, −1.1844]`** | **`−0.07583 [−0.09927, −0.04993]`** |
| `ei_daily_on_court − team_daily` | `+0.2151 [+0.0570, +0.3736]` | `+0.01667 [+0.00732, +0.02682]` |
| `ei_daily_box − team_daily` | `+0.7293 [+0.4522, +1.0072]` | `+0.04125 [+0.02769, +0.05428]` |

### Playoffs (`n = 85` games, diagnostic only)

`ei_daily_on_court` improved margin RMSE by `−0.8463 [−1.6116, −0.2733]` over `ei_daily_box` (`16.8275` vs. `17.6738`), while still trailing `team_daily` (`+1.1751` RMSE).

## 3. Interpretation & Next Lever

1. **Stale on-court ratings explained ~70% of `#42`'s regular-season RMSE gap:** Refreshing on-court RAPM daily cut the gap to `team_daily` from `+0.7293` RMSE (`+0.04125` log loss) down to **`+0.2151` RMSE (`+0.01667` log loss)**, with massive, unambiguous possession-level (`−6.64` MSE) and game-level (`−0.51` RMSE, `+4.5%` accuracy) improvements.
2. **Remaining gap (`+0.215` RMSE) points directly to availability/minutes (`#170`) & expected rotations (`#240`):** These forecasts still used `#39`'s naive 10-game rolling minutes baseline with zero pregame injury awareness and frozen 2019–23 calibration (`slope = 1.2267`).
