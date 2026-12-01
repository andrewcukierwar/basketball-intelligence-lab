# Post-freeze external EPM diagnostics (#227)

[Issue #227][issue] · [Frozen candidate manifest (#226)](epm-candidate-manifest-v1.json) · [Benchmark inventory (#225)](epm-benchmark-inventory.md) · [EXP-0033](../experiment-log.md#exp-0033--post-freeze-external-epm-diagnostics-for-ei-v1-daily-r1pp-frozen)

> **Attribution & ADR-0001 notice:** EPM data: `dunksandthrees.com` (archived public page), used with written permission, non-commercial use only. All results below are **strictly post-freeze diagnostics (Gate G6 — non-gating)**. `bil.models.epm_external_diagnostics` verified the frozen `#226` candidate manifest SHA-256 (`9a4a60be9bfbdf580153aac75557780b3cc38a7970c4d79f2159cb1164f8caf0`) before reading any EPM capture. **Correlation is not predictive validity**, and no EPM rating or error was used to train, calibrate, or select BIL models.

## 1. Like-for-like Expected EPM agreement (2024–25)

- **Comparison:** Frozen `#226` candidate (`ei-v1-daily-r1pp-frozen`, `issue-36-v1` `as_of = 2025-07-01`) vs. archived public `Expected EPM` (`20250718200357.html`, `game_dt = 2025-06-22`).
- **Alignment:** `date_offset` (`lag_days = 9`, immediately post-Finals Game 7; zero NBA games played between `2025-06-22` and `2025-07-01`).
- **Missingness & coverage:** `579` total matched players (`482` with `window_possessions >= 1,000`), `8` `epm_only`, `347` `bil_only` (2-year window includes prior-season players absent from 2024–25 EPM), `0` dropped missing EPM rows, `0` multi-stint EPM rows, `0` cold/no-box-history matched players, `0` missing `#217` birthdates on the `>= 1,000` cohort.

### Primary cohort (`window_possessions >= 1,000`, `n = 482`, 2,000 player-cluster draws, seed `227`)

| Side | Pearson `r` (95% CI) | Spearman `ρ` (95% CI) | MAE | RMSE (95% CI) | Bias (`BIL − EPM`) | Top-25 / Top-50 | `EI − SPM` `r` Δ (95% CI) |
| --- | --- | --- | ---: | --- | ---: | --- | --- |
| **Offense** | **0.888** `[0.862, 0.910]` | **0.852** `[0.818, 0.881]` | 0.836 | 1.015 `[0.959, 1.067]` | +0.523 | 72% / 76% | +0.015 `[−0.005, +0.036]` |
| **Defense** | **0.842** `[0.812, 0.867]` | **0.826** `[0.785, 0.857]` | 0.463 | 0.597 `[0.552, 0.643]` | +0.219 | 56% / 60% | **+0.257** `[+0.201, +0.318]` |
| **Total** | **0.874** `[0.847, 0.897]` | **0.852** `[0.821, 0.880]` | 1.089 | 1.312 `[1.238, 1.383]` | +0.742 | 76% / 68% | **+0.068** `[+0.038, +0.099]` |

### Exposure, age (`#217`), and shot-volume (`FGA/36`) slices on 2024–25 Expected EPM

| Slice | `n` | Off `r` / `ρ` | Off RMSE / Bias | Def `r` | Def RMSE / Bias | Total `r` / `ρ` | Total RMSE / Bias |
| --- | ---: | --- | --- | ---: | --- | --- | --- |
| All matched (no threshold) | 579 | 0.809 / 0.799 | 1.229 / +0.617 | 0.775 | 0.694 / +0.271 | 0.806 / 0.789 | 1.574 / +0.888 |
| Exposure `1,000–2,999` poss | 83 | 0.829 / 0.789 | 1.217 / +1.056 | 0.655 | 0.764 / +0.520 | 0.807 / 0.816 | 1.772 / +1.575 |
| Exposure `>= 3,000` poss | 399 | 0.884 / 0.844 | 0.967 / +0.412 | 0.868 | 0.556 / +0.156 | 0.879 / 0.861 | 1.194 / +0.568 |
| Age `< 23` (`>= 1,000`) | 83 | 0.795 / 0.800 | 0.999 / +0.534 | 0.875 | 0.598 / +0.259 | 0.849 / 0.815 | 1.330 / +0.793 |
| Age `23–<27` (`>= 1,000`) | 185 | 0.889 / 0.824 | 0.997 / +0.515 | 0.821 | 0.606 / +0.241 | 0.859 / 0.823 | 1.320 / +0.757 |
| Age `27–<31` (`>= 1,000`) | 119 | 0.897 / 0.870 | 0.984 / +0.451 | 0.829 | 0.601 / +0.226 | 0.876 / 0.834 | 1.267 / +0.676 |
| Age `>= 31` (`>= 1,000`) | 95 | 0.895 / 0.858 | 1.096 / +0.619 | 0.860 | 0.573 / +0.131 | 0.877 / 0.867 | 1.333 / +0.750 |
| `FGA/36 < 8` (`>= 1,000`) | 43 | 0.733 / 0.700 | 1.363 / +1.127 | 0.730 | 0.676 / +0.289 | 0.780 / 0.752 | 1.782 / +1.416 |
| `FGA/36 8–<16` (`>= 1,000`) | 345 | 0.829 / 0.818 | 1.009 / +0.660 | 0.840 | 0.605 / +0.241 | 0.842 / 0.848 | 1.327 / +0.901 |
| `FGA/36 >= 16` (`>= 1,000`) | 89 | **0.926 / 0.916** | 0.799 / −0.311 | **0.890** | 0.520 / +0.102 | **0.932 / 0.928** | 0.932 / −0.209 |
| `FGA/36` missing (`>= 1,000`) | 5 | 0.588 / 0.200 | 1.280 / +0.732 | 0.791 | 0.551 / +0.127 | 0.272 / 0.600 | 1.252 / +0.859 |

Diagnostic takeaways:
- Agreement is highest among high-volume starters (`FGA/36 >= 16`: total `r = 0.932`, `ρ = 0.928`, bias `−0.209`) and high-exposure players (`>= 3,000` poss: total `r = 0.879`, defense `r = 0.868`).
- The `+0.742` mean total offset (`BIL − EPM`) is concentrated in lower-exposure (`1,000–2,999` poss: `+1.575`) and lower-usage (`FGA/36 < 8`: `+1.416`) players, reflecting centering/baseline scale differences rather than rank ordering.
- Agreement is stable across all four `#217` age bands (`r = 0.849`–`0.877`).

## 2. Cross-variant retrospective reference (2021–24 Season Actual EPM) and 2025–26 box-only reference

Kept strictly separate from 2024–25 like-for-like Expected EPM (per `#225` §4.2):

| Season | Variant & alignment | `n` (`>= 1,000`) | Off `r` | Def `r` | Total `r` / `ρ` | Total RMSE / Bias |
| --- | --- | ---: | ---: | ---: | --- | --- |
| 2021–22 | Cross-variant (Season Actual EPM regular vs BIL `2022-10-01`) | 478 | 0.839 | 0.702 | 0.817 / 0.785 | 1.804 / +0.626 |
| 2022–23 | Cross-variant (Season Actual EPM regular vs BIL `2023-07-01`) | 450 | 0.864 | 0.610 | 0.798 / 0.764 | 1.990 / +0.772 |
| 2023–24 | Cross-variant (Season Actual EPM regular vs BIL `2024-10-01`) | 457 | 0.879 | 0.690 | 0.839 / 0.809 | 1.923 / +0.866 |
| 2025–26 (`#42` D1) | Box-only stale on-court (`#42` archived; `game_dt = 2026-06-13`) | 398 | 0.823 | 0.691 | 0.779 / 0.748 | 1.574 / +0.542 |

## 3. Game-forecast head-to-head vs. EPM

**Status: `UNAVAILABLE`.** Per [#225 (`epm-benchmark-inventory.md` §3)](epm-benchmark-inventory.md), zero permitted contemporaneous pre-tip EPM game-prediction captures exist in BIL. No direct predictive parity claim vs. EPM game forecasts is made.

## 4. Pinned provenance

- **Frozen `#226` candidate manifest:** `docs/research/epm-candidate-manifest-v1.json` (`9a4a60be9bfbdf580153aac75557780b3cc38a7970c4d79f2159cb1164f8caf0`)
- **Private diagnostics receipt:** `data/processed/expected_impact/issue-227-v1/diagnostics.json` (`3547dc3d0f2b47b63b1281791ba1ee84881350098606c083ce3a41a8b04792ac`)
- **Permitted EPM captures:** `20250718200357.html` (`93189c0b...`), `20240701155753.html` (`6db67c2c...`), `20230705024653.html` (`1e86fa8a...`), `20220703130813.html` (`ffe649f5...`).

[issue]: https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/227
