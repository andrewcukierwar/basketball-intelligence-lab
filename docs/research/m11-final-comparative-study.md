# M11 final ten-arm comparative study (#349)

[Issue #349](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/349) · [Preregistered plan](m11-final-plan.md) · Freeze manifest [`m11-final-freeze.json`](m11-final-freeze.json) · Results [`m11-final-benchmark.json`](m11-final-benchmark.json) · Runner `bil.evaluation.m11_final` · [Protocol](m11-benchmark-protocol.md) · [M11 v1](m11-v1-benchmark.md) · ADR-0072

**Evidence class: Experimental.**
- **Exposure.** Gold 2023–25 was previously inspected, and Silver 2025–26 is development-exposed (ADR-0051).
- **Not new evidence.** Every arm's own shared-view numbers had already been published, so the leaderboard tables are not new evidence. Every frontier model (xPM v2, ARC v2) is itself outcome-informed.
- **What is new.** The head-to-head, the regime error-correlation and disagreement statistics, and the pre-2023 meta-ensemble. Their definitions and promotion rules were committed in [the plan](m11-final-plan.md) (`6eb2781`) before any of them ran.
- **No untouched cohort.** There is no 2026–27 cohort pin and no 2026–27 daily export, so no untouched cohort was scored.
- **What a promotion means.** It makes a mechanism an M12 (#48) candidate that must be tested on a fresh, preregistered cohort. It is not a confirmatory finding.
- **No retuning.** No model was fit, tuned or dropped after scoring.

> **Supplement v1 (#520, 2026-12-11).** [m11-final-supplement-v1.md](m11-final-supplement-v1.md) and [its JSON](m11-final-supplement-v1.json) correct and extend this study. They are post hoc, and they change no model, weight or registered verdict. They supersede these readings below:
> - the defense finding (Summary item 5 and "Not mechanisms"): role-only views vs. component swaps;
> - the year-to-year stability ranking: a common player panel changes it, and LEBRON drops from near the top to second-last;
> - the ARC mechanism input (Errata 1);
> - Errata 4 and 5: the residual correlations and the playoff game ensemble tests are now published.
>
> The updated M12 interpretation is in [supplement §6](m11-final-supplement-v1.md#6-updated-m12-interpretation).

## Summary

1. **The ten models form two paradigms.** One cluster correlates at 0.92–0.98 on possession signals: `epm_v2`, `ei_daily`, `darko_dpm`, `current_pulse` and `arc`. All five are box-prior models updated daily. The second group correlates with that cluster at only 0.76–0.84: `lebron`, `openrapm`, `pipm_classic` and `bpm_bpm2`. These are RAPM-centred or box-composite models with luck or team adjustments. `xpm` sits between the two (0.81–0.91). Within the cluster, `current_pulse` correlates with `darko_dpm` at 0.96 on signals and 0.997 on projected-game errors.
2. **Orthogonal signal comes mostly from outside the tight box-prior cluster, not from the frontier Kalman model.** The ensemble weights were fit only on 2021–23. Adding `xpm`, `lebron`, `openrapm`, `bpm_bpm2`, `pipm_classic` or `arc` to DARKO+EPM v2 lowers Gold possession MSE and `var_mse`, with intervals below 0, and the Silver point estimates agree. `xpm` gives the largest increment, and `arc` is the one cluster member that adds possession signal. `current_pulse` adds nothing beyond DARKO+EPM v2: Gold −0.22 [−0.53, +0.10] possession MSE, +0.08 [−0.03, +0.20] projected-game margin MSE.
3. **A leak-free ten-arm ensemble beats DARKO+EPM v2 everywhere in the regular season.**
   - Possessions: −3.31 [−4.45, −2.19] in Gold and −5.01 [−7.12, −3.11] in Silver.
   - Projected-game margin MSE: −2.35 [−3.90, −0.80] in Gold and −7.19 [−9.83, −4.51] in Silver.

   On point estimates the ensemble also beats the best dev-scaled single arm (Gold: `all` 14,251.69 vs `single:xpm` 14,254.39). No paired test of `all` against single arms was registered. The gain does not carry into the playoffs, where it is inconclusive in both cohorts.
4. **Unique signal.** With all ten arms present, only `xpm` (Gold possessions −0.97 [−1.36, −0.61]) and `arc` (−0.45 [−0.76, −0.13]) carry unique possession signal in Gold. `bpm_bpm2` carries unique projected-game signal (−0.20 [−0.33, −0.09]). `openrapm` carries unique signal in Silver on every measure. `ei_daily` is slightly harmful on Gold `var_mse` once EPM v2 is present.
5. **Offense and defense diverge** (#481 confirmed on ten arms). **Superseded (#520):** these are role-only readings. As component swaps, the defensive finding holds only with DARKO as the reference, and offense shows larger disagreement in points; see [supplement §5–6](m11-final-supplement-v1.md#5-defense-role-only-views-vs-component-swaps).
   - DARKO's offense-only signal is at or near the best. No arm has a significantly lower offense-only `var_mse` in either cohort; `current_pulse` is lower only on the Silver point estimate (−0.3).
   - On defense-only `var_mse`, `xpm` (−4.4 Gold, −3.9 Silver), `arc`, `epm_v2` and `current_pulse` all beat DARKO in both cohorts, with intervals below 0.
   - On level-free two-way blend weights (post hoc; see Errata), only `epm_v2` (1.32) and `xpm` (1.20–1.24) exceed 1 on defense in both cohorts. Against those two, the least-squares blend would give DARKO's defensive component negative weight (Inferred).
6. **Mechanism verdicts** under the registered rule (plan §6):
   - **Promote** (M12 candidates): xPM's luck-adjusted targets and future-margin stack tuning.
   - **Test in M12:** stint-level Kalman filtering, the 2PA luck weight, Box Adj, and possession-scarcity action EV.
   - **Do not promote:** filter-time full block covariance and the four-model GBDT prior stack.

## What was run

| Step | Commit | Result |
| --- | --- | --- |
| Plan, runner `bil.evaluation.m11_final` and tests | `6eb2781` | Plan §§1–7 registered before any new statistic |
| Freeze r1 | `d11d4f2` (code `6eb2781`), pushed before scoring | Shared run reproduced every arm's own record. `analysis` then stopped at its first step: `ContextHead.offset` refuses the head's own fit set. No analysis statistic had been computed. |
| Fix and freeze r2 | `9a6e9a5`, `132aed6`, pushed before rescoring | The development target applies the frozen gamma directly, as `m11.development_intercepts` does. Recorded in the manifest's `amendments`. |
| Shared run (`m11_final shared` → unedited `m11_run.run`) | `132aed6` | 148 s, 2.02 GiB peak RSS. `benchmark.json` and `metrics.csv` are byte-identical to r1. |
| Reproduction against each arm's own record | `132aed6` | 360 checks, max gap **0.0**. Possession MSE in all three views, plus margin RMSE and log loss in all three game slots, on every cohort. Seven arms are checked against `m11-v1-benchmark.json`; `xpm`, `current_pulse` and `arc` against their own frozen shared runs. |
| Analysis (`m11_final analysis`) | `132aed6` | 86 s. Recomputes every signal and head. 176 checks against the shared run (intercepts, projected heads, matched and calibrated MSE, margin RMSE), max gap 3.6e-12. |
| Report (`m11_final report`) | `132aed6` | `m11-final-benchmark.json` |

The M11 harness (`m11.py`, `m11_run.py`, `m11_inputs.py`, `m11_ratings.py`) and the protocol were not edited. `m11_v1.py` gained only a `names` parameter on its summary helpers, which defaults to the v1 arms.

## Arms and bindings

| Arm | Family | Freeze (status at HEAD) | Config hash | Rating artifact | Game replacement |
| --- | --- | --- | --- | --- | --- |
| `epm_v2` | EPM v2 (#438) | `epm-freeze-v3` (passes) | `0745cf52…` | `epm_v2/outer-v1/combined/epm_v2.parquet` `c4b8daba…` | #218 cold proxy |
| `ei_daily` | EPM v1 continuity | M9.6 archive | `b3cf2c9c…` | M11 rating cache | M9.6 cold pair |
| `darko_dpm` | DARKO (M9.6 v2) | M9.6 archive | `b3cf2c9c…` | M11 rating cache | M9.6 cold pair |
| `lebron` | LEBRON v2, lag 1 | `lebron-freeze-v2` (passes) | `cae322cb…` | M11 rating cache | −2.7 |
| `openrapm` | OpenRAPM v3 | `openrapm-freeze-v3` (release and baseline checked) | `dd02b9c9…` | `openrapm/v3/asof` partitions | 0 |
| `pipm_classic` | PIPM (#332) | `pipm-freeze-v1` (ADR-0058 harness drift only) | `0b15f438…` | `pipm-validation-v1/native` `c28e5ae0…` | −2.0 |
| `bpm_bpm2` | BPM 2.0 (#338) | `bpm-freeze-v3` (passes; exports made under its identical-rating predecessor v2, ADR-0071) | `7a81b93b…` | `bpm-validation-v2/native` `bbf5f00a…` | −2.0 |
| `xpm` | xPM v2 (M11a) | `xpm-freeze-v2` (historical: `b2b_matched`, `code_sha256` and `inputs_sha256` drift, ADR-0063; verified at `4278667`) | `a0b5c239…` | `xpm-validation-v2/native` `48bedb32…` | −2.0 |
| `current_pulse` | PULSE current (M11b) | `pulse-freeze-v1` (passes) | `4177908b…` | `pulse-validation-v1/native-rebind` `21bf0ec7…` | 0 |
| `arc` | ARC v2 (M11c) | `arc-loki-freeze-v2` (historical: #470 edits to `arc.py`, `loki.py`, `validation.py` and the methodology doc; replay verified at `25eed2c`, #468) | `33abced2…` | `arc_loki/validation-v3/canonical/arc.parquet` `259bfbea…` | 0 |

The runner refuses any drift beyond the documented sets. Each artifact is pinned by SHA-256 to the export its validation scored. The scorer never fits or modifies a model.

**Excluded before scoring:**
- `loki`, which does not advance;
- `season_pulse_ahead`, a second PULSE estimand;
- every ablation arm;
- M11 v1's exclusions.

**Cohorts.** These are identical to M11 v1:

| Cohort | Possessions | Team games |
| --- | --- | --- |
| Gold regular season | 418,479 | 2,455 |
| Silver regular season | 210,318 | 1,225 |
| Gold playoffs | 26,725 | 166 |
| Silver playoffs | 13,678 | 85 |

Projected-minutes cold share is 0 for every arm. Actual-minutes cold share is at most 0.26%.

## Leaderboard: regular season

`context_matched` is the registered primary. `mean_error` is y − prediction, and `var_mse` = MSE − mean_error² is level-free. Game columns use projected minutes (the pregame view) and actual minutes (an oracle diagnostic). Arms are sorted by matched MSE; lower is better. The machine-readable record has Brier, margin MAE, calibration intercepts, `context_free`, the native diagnostic, segments, role-only views and paired intervals.

**outer_gold_2023_25**

| Arm | Matched MSE | mean_error | var_mse | Calibrated | Proj. RMSE | Proj. log loss | Proj. calib. slope | Actual RMSE | Actual log loss |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `xpm` | 14,255.78 | -0.86 | 14,255.05 | 14,257.15 | 13.990 | 0.6036 | 1.17 | 13.886 | 0.5924 |
| `current_pulse` | 14,257.85 | -1.50 | 14,255.60 | 14,257.05 | 14.056 | 0.6067 | 1.29 | 13.954 | 0.5951 |
| `arc` | 14,258.46 | -1.02 | 14,257.41 | 14,258.16 | 14.031 | 0.6060 | 1.24 | 13.942 | 0.5955 |
| `epm_v2` | 14,258.86 | -1.70 | 14,255.99 | 14,258.26 | 14.021 | 0.6054 | 1.22 | 13.932 | 0.5955 |
| `ei_daily` | 14,259.29 | -1.13 | 14,258.02 | 14,262.74 | 14.086 | 0.6078 | 1.23 | 14.006 | 0.5991 |
| `lebron` | 14,263.13 | -2.06 | 14,258.89 | 14,261.68 | 14.055 | 0.6086 | 1.13 | 14.065 | 0.6006 |
| `darko_dpm` | 14,267.50 | -3.43 | 14,255.76 | 14,256.41 | 14.061 | 0.6075 | 1.28 | 13.895 | 0.5930 |
| `openrapm` | 14,274.46 | -3.77 | 14,260.25 | 14,260.40 | 14.010 | 0.6065 | 1.15 | 13.975 | 0.5955 |
| `team_daily` | 14,277.64 | +1.77 | 14,274.50 | 14,277.64 | 14.091 | 0.6097 | 1.16 | 14.091 | 0.6097 |
| `pipm_classic` | 14,283.42 | -4.23 | 14,265.50 | 14,266.91 | 14.360 | 0.6244 | 1.38 | 14.279 | 0.6144 |
| `bpm_bpm2` | 14,293.11 | -5.35 | 14,264.52 | 14,267.61 | 13.980 | 0.6045 | 1.19 | 13.899 | 0.5932 |
| `hca` | 14,293.65 | +1.77 | 14,290.51 | 14,293.65 | 15.735 | 0.6897 | 0.04 | 15.735 | 0.6897 |

**silver_2025_26**

| Arm | Matched MSE | mean_error | var_mse | Calibrated | Proj. RMSE | Proj. log loss | Proj. calib. slope | Actual RMSE | Actual log loss |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `current_pulse` | 14,281.83 | -0.54 | 14,281.54 | 14,286.24 | 14.698 | 0.6059 | 1.28 | 14.459 | 0.5936 |
| `xpm` | 14,283.00 | +0.00 | 14,283.00 | 14,288.35 | 14.511 | 0.5981 | 1.16 | 14.302 | 0.5880 |
| `epm_v2` | 14,283.22 | -0.81 | 14,282.56 | 14,288.26 | 14.662 | 0.6068 | 1.21 | 14.472 | 0.5961 |
| `arc` | 14,283.27 | +0.15 | 14,283.24 | 14,287.42 | 14.684 | 0.6046 | 1.20 | 14.480 | 0.5946 |
| `ei_daily` | 14,285.35 | -0.62 | 14,284.97 | 14,292.18 | 14.753 | 0.6111 | 1.20 | 14.579 | 0.6013 |
| `lebron` | 14,286.07 | -1.69 | 14,283.21 | 14,287.36 | 14.674 | 0.6032 | 1.16 | 14.536 | 0.5944 |
| `darko_dpm` | 14,290.49 | -2.71 | 14,283.17 | 14,285.51 | 14.729 | 0.6073 | 1.34 | 14.450 | 0.5934 |
| `openrapm` | 14,293.43 | -3.18 | 14,283.32 | 14,284.26 | 14.433 | 0.5870 | 1.08 | 14.262 | 0.5780 |
| `pipm_classic` | 14,299.29 | -2.80 | 14,291.47 | 14,298.36 | 14.990 | 0.6160 | 1.43 | 14.795 | 0.6053 |
| `team_daily` | 14,303.83 | +1.85 | 14,300.41 | 14,303.84 | 14.544 | 0.5948 | 1.26 | 14.544 | 0.5948 |
| `bpm_bpm2` | 14,306.67 | -3.76 | 14,292.53 | 14,303.71 | 14.499 | 0.5936 | 1.27 | 14.232 | 0.5820 |
| `hca` | 14,321.57 | +1.84 | 14,318.17 | 14,321.57 | 16.430 | 0.6873 | 0.05 | 16.430 | 0.6873 |

**Reading.**
- **Gold.** `xpm` leads the primary view. On `var_mse`, four arms are within 1 point² of one another: `xpm` (14,255.05), `current_pulse` (14,255.60), `darko_dpm` (14,255.76) and `epm_v2` (14,255.99). `bpm_bpm2` has the lowest projected-game margin RMSE (13.980), as in M11 v1. `xpm` is second (13.990).
- **Silver.** `openrapm` has the lowest projected-game RMSE (14.433) and log loss (0.5870).
- **Calibration.** Every player model is **under-confident** on games. The logistic recalibration slope of the outcome on the predicted log-odds is above 1, so the win probabilities should be pushed further from 0.5. `current_pulse`, `darko_dpm` and `pipm_classic` are the most under-confident (1.28–1.43).

## Playoffs

Ratings are held at the last regular-season checkpoint. The matched view carries the #403 level bias, which grows in starter-heavy playoffs, so arms are sorted by `var_mse`. There are about 8 playoff week clusters per season, so the playoff week intervals are unreliable.

**outer_gold_2023_25 playoffs**

| Arm | Matched MSE | var_mse | Calibrated | Proj. RMSE | Proj. log loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| `lebron` | 14,170.20 | 14,138.89 | 14,142.38 | 16.594 | 0.6615 |
| `openrapm` | 14,203.69 | 14,140.27 | 14,154.81 | 16.455 | 0.6509 |
| `xpm` | 14,162.27 | 14,140.48 | 14,146.06 | 16.292 | 0.6418 |
| `ei_daily` | 14,167.51 | 14,140.80 | 14,144.28 | 16.277 | 0.6319 |
| `epm_v2` | 14,175.98 | 14,140.99 | 14,148.35 | 16.317 | 0.6350 |
| `pipm_classic` | 14,231.24 | 14,142.26 | 14,158.36 | 16.396 | 0.6497 |
| `current_pulse` | 14,180.77 | 14,142.68 | 14,154.72 | 16.401 | 0.6388 |
| `bpm_bpm2` | 14,250.35 | 14,144.04 | 14,154.32 | 16.392 | 0.6491 |
| `darko_dpm` | 14,207.87 | 14,144.42 | 14,158.35 | 16.591 | 0.6451 |
| `arc` | 14,172.61 | 14,144.85 | 14,156.27 | 16.373 | 0.6380 |
| `team_daily` | 14,157.76 | 14,157.68 | 14,157.76 | 16.066 | 0.6395 |
| `hca` | 14,166.97 | 14,166.89 | 14,166.97 | 16.931 | 0.6817 |

**silver_2025_26 playoffs**

| Arm | Matched MSE | var_mse | Calibrated | Proj. RMSE | Proj. log loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| `team_daily` | 14,080.98 | 14,076.41 | 14,080.97 | 15.816 | 0.6498 |
| `xpm` | 14,103.19 | 14,080.01 | 14,086.30 | 16.628 | 0.6705 |
| `epm_v2` | 14,111.85 | 14,082.54 | 14,087.43 | 16.886 | 0.6862 |
| `current_pulse` | 14,118.20 | 14,082.68 | 14,093.29 | 16.827 | 0.6768 |
| `lebron` | 14,131.77 | 14,083.12 | 14,093.66 | 17.055 | 0.7050 |
| `arc` | 14,101.28 | 14,083.67 | 14,088.99 | 17.070 | 0.6917 |
| `darko_dpm` | 14,150.04 | 14,085.50 | 14,099.94 | 17.042 | 0.6835 |
| `openrapm` | 14,152.70 | 14,086.39 | 14,102.33 | 16.830 | 0.6982 |
| `ei_daily` | 14,118.84 | 14,087.88 | 14,093.00 | 17.091 | 0.6931 |
| `pipm_classic` | 14,170.99 | 14,088.42 | 14,101.86 | 16.813 | 0.6806 |
| `bpm_bpm2` | 14,192.52 | 14,090.83 | 14,099.71 | 16.438 | 0.6763 |
| `hca` | 14,101.51 | 14,096.99 | 14,101.51 | 17.431 | 0.6876 |

In both playoff cohorts the player-impact arms are within about 6 (Gold) and 11 (Silver) points² of one another on `var_mse`. `team_daily` has the lowest projected margin RMSE in both playoff cohorts and the lowest Silver playoff possession `var_mse`. On Gold playoff possessions, 7 of 10 player arms beat `team_daily` on paired `var_mse`, with intervals below 0. Examples are `xpm` −17.20 [−27.83, −6.58], `lebron` −18.79 [−35.04, −2.96] and `ei_daily` −16.88 [−27.91, −6.06]. In Silver every player arm is inconclusive against it. There is no consistent playoff advantage on games, and the player-model possession advantage shows only in Gold.

## Player diagnostics: next-season RAPM and stability

The target is the following season's independent single-season zero-prior RAPM, for players with at least 250 possessions per role. Stability is the year-to-year correlation of the last regular-season snapshot. The pools differ by arm: models that keep inactive players have larger pools.

| Arm | Next-season RAPM r (2023→24) | (2024→25) | Year-to-year total r (2023→24) | (2024→25) |
| --- | ---: | ---: | ---: | ---: |
| `epm_v2` | 0.436 | 0.436 | 0.791 | 0.690 |
| `ei_daily` | 0.421 | 0.424 | 0.818 | 0.768 |
| `darko_dpm` | 0.445 | 0.420 | 0.927 | 0.911 |
| `lebron` | 0.411 | 0.447 | 0.889 | 0.881 |
| `openrapm` | 0.417 | 0.407 | 0.718 | 0.676 |
| `pipm_classic` | 0.461 | 0.467 | 0.835 | 0.816 |
| `bpm_bpm2` | 0.395 | 0.374 | 0.820 | 0.811 |
| `xpm` | 0.446 | 0.481 | 0.845 | 0.857 |
| `current_pulse` | 0.426 | 0.443 | 0.925 | 0.932 |
| `arc` | 0.389 | 0.409 | 0.910 | 0.917 |

`xpm` and `pipm_classic` predict next-season RAPM best (`xpm` 0.446 and 0.481; `pipm_classic` 0.461 and 0.467). `bpm_bpm2` and `arc` predict it worst. The daily box-prior paradigm is the most stable year to year: `darko_dpm`, `current_pulse` and `arc` are all at least 0.91. `openrapm` (0.68–0.72) and `epm_v2` (0.69–0.79) are the least stable. **Superseded (#520):** these stability values come from each arm's own player pool, which ranges from 507 to 2,154 players. On a common panel of 507 and 517 players, `current_pulse`, `arc` and `darko_dpm` stay the most stable. LEBRON falls to 0.777 and 0.738, and EPM v2 rises to 0.822 and 0.807; see [supplement §2](m11-final-supplement-v1.md#2-year-to-year-stability-on-a-common-player-panel-p2).

## Head-to-head

`analysis.cohorts.<cohort>.head_to_head` holds all 66 unordered pairs of the twelve names. For each pair it reports the paired MSE and paired `var_mse` difference, for `context_matched` and `context_calibrated`, with game- and week-clustered 95% intervals, on the regular season and the playoffs. The runner checks that these possession predictions reproduce the shared run to within 1e-9 before using them. The reading largely matches M11 v1 and the frontier validations; the regime tables below give the detail.

## Error correlation and disagreement by regime

### Signal and error correlation (Gold; Silver is in the JSON)

Possession signals are the centered on-court ΣO − ΣD of each arm. Game errors are actual margin minus the calibrated projected-minutes margin. Game errors correlate at 0.97–0.998 because outcome noise is shared, so their *spread* matters more than their level: `darko_dpm`–`current_pulse` is 0.997, while `pipm_classic`–`xpm` is 0.969.

**outer_gold_2023_25: total signal correlation**

| | `epm_v2` | `ei_daily` | `darko_dpm` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `epm_v2` | 1.00 | 0.98 | 0.95 | 0.81 | 0.81 | 0.84 | 0.84 | 0.91 | 0.94 | 0.94 |
| `ei_daily` | 0.98 | 1.00 | 0.93 | 0.79 | 0.79 | 0.81 | 0.82 | 0.88 | 0.93 | 0.92 |
| `darko_dpm` | 0.95 | 0.93 | 1.00 | 0.79 | 0.83 | 0.82 | 0.84 | 0.89 | 0.96 | 0.94 |
| `lebron` | 0.81 | 0.79 | 0.79 | 1.00 | 0.82 | 0.82 | 0.83 | 0.84 | 0.79 | 0.78 |
| `openrapm` | 0.81 | 0.79 | 0.83 | 0.82 | 1.00 | 0.84 | 0.88 | 0.82 | 0.81 | 0.76 |
| `pipm_classic` | 0.84 | 0.81 | 0.82 | 0.82 | 0.84 | 1.00 | 0.86 | 0.84 | 0.81 | 0.80 |
| `bpm_bpm2` | 0.84 | 0.82 | 0.84 | 0.83 | 0.88 | 0.86 | 1.00 | 0.81 | 0.82 | 0.79 |
| `xpm` | 0.91 | 0.88 | 0.89 | 0.84 | 0.82 | 0.84 | 0.81 | 1.00 | 0.90 | 0.89 |
| `current_pulse` | 0.94 | 0.93 | 0.96 | 0.79 | 0.81 | 0.81 | 0.82 | 0.90 | 1.00 | 0.93 |
| `arc` | 0.94 | 0.92 | 0.94 | 0.78 | 0.76 | 0.80 | 0.79 | 0.89 | 0.93 | 1.00 |

**outer_gold_2023_25: offense signal correlation**

| | `epm_v2` | `ei_daily` | `darko_dpm` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `epm_v2` | 1.00 | 0.99 | 0.96 | 0.85 | 0.85 | 0.88 | 0.87 | 0.94 | 0.95 | 0.95 |
| `ei_daily` | 0.99 | 1.00 | 0.94 | 0.84 | 0.83 | 0.86 | 0.85 | 0.93 | 0.94 | 0.93 |
| `darko_dpm` | 0.96 | 0.94 | 1.00 | 0.85 | 0.88 | 0.88 | 0.88 | 0.95 | 0.96 | 0.95 |
| `lebron` | 0.85 | 0.84 | 0.85 | 1.00 | 0.88 | 0.87 | 0.90 | 0.88 | 0.85 | 0.79 |
| `openrapm` | 0.85 | 0.83 | 0.88 | 0.88 | 1.00 | 0.90 | 0.91 | 0.87 | 0.86 | 0.81 |
| `pipm_classic` | 0.88 | 0.86 | 0.88 | 0.87 | 0.90 | 1.00 | 0.91 | 0.88 | 0.86 | 0.84 |
| `bpm_bpm2` | 0.87 | 0.85 | 0.88 | 0.90 | 0.91 | 0.91 | 1.00 | 0.87 | 0.86 | 0.82 |
| `xpm` | 0.94 | 0.93 | 0.95 | 0.88 | 0.87 | 0.88 | 0.87 | 1.00 | 0.95 | 0.93 |
| `current_pulse` | 0.95 | 0.94 | 0.96 | 0.85 | 0.86 | 0.86 | 0.86 | 0.95 | 1.00 | 0.95 |
| `arc` | 0.95 | 0.93 | 0.95 | 0.79 | 0.81 | 0.84 | 0.82 | 0.93 | 0.95 | 1.00 |

**outer_gold_2023_25: defense signal correlation**

| | `epm_v2` | `ei_daily` | `darko_dpm` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `epm_v2` | 1.00 | 0.97 | 0.92 | 0.76 | 0.77 | 0.79 | 0.80 | 0.85 | 0.93 | 0.94 |
| `ei_daily` | 0.97 | 1.00 | 0.91 | 0.72 | 0.73 | 0.75 | 0.78 | 0.81 | 0.92 | 0.92 |
| `darko_dpm` | 0.92 | 0.91 | 1.00 | 0.75 | 0.75 | 0.72 | 0.78 | 0.79 | 0.93 | 0.92 |
| `lebron` | 0.76 | 0.72 | 0.75 | 1.00 | 0.80 | 0.77 | 0.73 | 0.76 | 0.73 | 0.78 |
| `openrapm` | 0.77 | 0.73 | 0.75 | 0.80 | 1.00 | 0.75 | 0.76 | 0.80 | 0.74 | 0.77 |
| `pipm_classic` | 0.79 | 0.75 | 0.72 | 0.77 | 0.75 | 1.00 | 0.80 | 0.78 | 0.74 | 0.76 |
| `bpm_bpm2` | 0.80 | 0.78 | 0.78 | 0.73 | 0.76 | 0.80 | 1.00 | 0.72 | 0.77 | 0.79 |
| `xpm` | 0.85 | 0.81 | 0.79 | 0.76 | 0.80 | 0.78 | 0.72 | 1.00 | 0.82 | 0.83 |
| `current_pulse` | 0.93 | 0.92 | 0.93 | 0.73 | 0.74 | 0.74 | 0.77 | 0.82 | 1.00 | 0.91 |
| `arc` | 0.94 | 0.92 | 0.92 | 0.78 | 0.77 | 0.76 | 0.79 | 0.83 | 0.91 | 1.00 |

**outer_gold_2023_25: projected game error_correlation**

| | `epm_v2` | `ei_daily` | `darko_dpm` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `epm_v2` | 1.000 | 0.998 | 0.996 | 0.980 | 0.985 | 0.976 | 0.987 | 0.990 | 0.996 | 0.997 |
| `ei_daily` | 0.998 | 1.000 | 0.996 | 0.976 | 0.981 | 0.972 | 0.983 | 0.988 | 0.996 | 0.996 |
| `darko_dpm` | 0.996 | 0.996 | 1.000 | 0.975 | 0.981 | 0.971 | 0.982 | 0.987 | 0.997 | 0.996 |
| `lebron` | 0.980 | 0.976 | 0.975 | 1.000 | 0.986 | 0.971 | 0.982 | 0.984 | 0.976 | 0.977 |
| `openrapm` | 0.985 | 0.981 | 0.981 | 0.986 | 1.000 | 0.974 | 0.984 | 0.986 | 0.981 | 0.982 |
| `pipm_classic` | 0.976 | 0.972 | 0.971 | 0.971 | 0.974 | 1.000 | 0.977 | 0.969 | 0.972 | 0.974 |
| `bpm_bpm2` | 0.987 | 0.983 | 0.982 | 0.982 | 0.984 | 0.977 | 1.000 | 0.978 | 0.982 | 0.984 |
| `xpm` | 0.990 | 0.988 | 0.987 | 0.984 | 0.986 | 0.969 | 0.978 | 1.000 | 0.986 | 0.989 |
| `current_pulse` | 0.996 | 0.996 | 0.997 | 0.976 | 0.981 | 0.972 | 0.982 | 0.986 | 1.000 | 0.995 |
| `arc` | 0.997 | 0.996 | 0.996 | 0.977 | 0.982 | 0.974 | 0.984 | 0.989 | 0.995 | 1.000 |

**outer_gold_2023_25: projected game prediction_correlation**

| | `epm_v2` | `ei_daily` | `darko_dpm` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `epm_v2` | 1.000 | 0.992 | 0.982 | 0.910 | 0.933 | 0.871 | 0.937 | 0.956 | 0.981 | 0.987 |
| `ei_daily` | 0.992 | 1.000 | 0.978 | 0.891 | 0.911 | 0.840 | 0.919 | 0.945 | 0.977 | 0.978 |
| `darko_dpm` | 0.982 | 0.978 | 1.000 | 0.885 | 0.912 | 0.825 | 0.913 | 0.941 | 0.983 | 0.978 |
| `lebron` | 0.910 | 0.891 | 0.885 | 1.000 | 0.940 | 0.864 | 0.919 | 0.932 | 0.890 | 0.897 |
| `openrapm` | 0.933 | 0.911 | 0.912 | 0.940 | 1.000 | 0.880 | 0.929 | 0.939 | 0.911 | 0.919 |
| `pipm_classic` | 0.871 | 0.840 | 0.825 | 0.864 | 0.880 | 1.000 | 0.891 | 0.855 | 0.831 | 0.855 |
| `bpm_bpm2` | 0.937 | 0.919 | 0.913 | 0.919 | 0.929 | 0.891 | 1.000 | 0.902 | 0.916 | 0.927 |
| `xpm` | 0.956 | 0.945 | 0.941 | 0.932 | 0.939 | 0.855 | 0.902 | 1.000 | 0.935 | 0.951 |
| `current_pulse` | 0.981 | 0.977 | 0.983 | 0.890 | 0.911 | 0.831 | 0.916 | 0.935 | 1.000 | 0.976 |
| `arc` | 0.987 | 0.978 | 0.978 | 0.897 | 0.919 | 0.855 | 0.927 | 0.951 | 0.976 | 1.000 |

**silver_2025_26: projected game error_correlation**

| | `epm_v2` | `ei_daily` | `darko_dpm` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `epm_v2` | 1.000 | 0.999 | 0.996 | 0.981 | 0.973 | 0.977 | 0.985 | 0.989 | 0.997 | 0.996 |
| `ei_daily` | 0.999 | 1.000 | 0.995 | 0.978 | 0.965 | 0.973 | 0.981 | 0.987 | 0.996 | 0.995 |
| `darko_dpm` | 0.996 | 0.995 | 1.000 | 0.977 | 0.971 | 0.975 | 0.983 | 0.985 | 0.998 | 0.995 |
| `lebron` | 0.981 | 0.978 | 0.977 | 1.000 | 0.979 | 0.976 | 0.983 | 0.984 | 0.977 | 0.976 |
| `openrapm` | 0.973 | 0.965 | 0.971 | 0.979 | 1.000 | 0.959 | 0.981 | 0.973 | 0.971 | 0.973 |
| `pipm_classic` | 0.977 | 0.973 | 0.975 | 0.976 | 0.959 | 1.000 | 0.977 | 0.965 | 0.973 | 0.971 |
| `bpm_bpm2` | 0.985 | 0.981 | 0.983 | 0.983 | 0.981 | 0.977 | 1.000 | 0.980 | 0.982 | 0.982 |
| `xpm` | 0.989 | 0.987 | 0.985 | 0.984 | 0.973 | 0.965 | 0.980 | 1.000 | 0.986 | 0.986 |
| `current_pulse` | 0.997 | 0.996 | 0.998 | 0.977 | 0.971 | 0.973 | 0.982 | 0.986 | 1.000 | 0.996 |
| `arc` | 0.996 | 0.995 | 0.995 | 0.976 | 0.973 | 0.971 | 0.982 | 0.986 | 0.996 | 1.000 |

### Regimes

Regime definitions are in plan §4. Masks use only pinned prior-season box logs and context columns.
- **Composition.** `starter_heavy` is 7.5% of Gold possessions but only 1.8% of Silver. 2024–25 had the fewest players averaging at least 28 minutes (123, against 129 and 141 in the two prior seasons), and an 8-of-10 threshold is steep.
- **Cells.** Each cell is the arm's `var_mse` minus `darko_dpm`'s, on the possessions in that regime. An asterisk means the game-clustered 95% interval excludes 0.
- **Blend weight.** After the slash is the registered outer-sample blend weight on the arm, `(1 + b)/2`.
  - **Caveat (independent review).** The registered slope runs through the origin on the matched view, so per-arm level differences (#403) leak into it.
  - Use the level-free weights in the table after these regime tables instead. A level-free weight of 0.5 means an even blend is optimal; a weight above 1 means DARKO's component should get negative weight.
  - The `var_mse` cells are level-free and unaffected. Blend weights are diagnostics only.
- **Role views.** `offense_only` and `defense_only` zero the other component under the shared head.
- **Other tables in the JSON.** The same tables against `epm_v2`, paired MSE, signal correlation and RMS disagreement are all in `analysis.cohorts.<cohort>.regimes`.

**outer_gold_2023_25, total: arm − `darko_dpm` Δvar_mse (game CI) and blend weight on arm**

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 418,479 | +0.2 / 1.26 | +2.3* / 0.97 | +3.1* / 0.64 | +4.5* / 0.19 | +9.7* / 0.14 | +8.8* / -0.07 | -0.7 / 0.99 | -0.2 / 1.21 | +1.7 / 0.89 |
| bench_heavy | 139,673 | -0.4 / 1.28 | +3.1* / 0.98 | +2.2 / 0.72 | +4.9* / 0.59 | +5.0 / 0.47 | +3.9 / 0.39 | -0.2 / 1.06 | -1.0 / 1.35 | +1.7 / 0.95 |
| blowout | 43,730 | -2.8 / 0.91 | -1.9 / 0.77 | +4.6 / 0.45 | +9.2* / 0.31 | +10.3 / 0.30 | +7.2 / 0.34 | +1.7 / 0.56 | -0.5 / 0.76 | +4.9 / 0.42 |
| clutch | 5,400 | -1.5 / -1.31 | +3.5 / -1.37 | -13.5 / 0.65 | +13.2 / 0.36 | +1.8 / 0.72 | -5.3 / 0.98 | +2.0 / -0.92 | -3.8 / -0.81 | -17.2* / -0.06 |
| def_specialist | 134,288 | +0.3 / 1.60 | +1.7 / 1.29 | +7.1* / 0.68 | +5.9* / -0.06 | +10.1* / 0.18 | +10.6* / -0.19 | -0.2 / 1.17 | -0.8 / 1.50 | +2.7 / 0.98 |
| established | 184,442 | +0.3 / 1.34 | +1.3 / 1.04 | +3.9 / 0.62 | +3.6* / 0.05 | +14.2* / 0.01 | +11.8* / -0.24 | -1.7 / 1.00 | +0.6 / 1.12 | +3.2* / 0.81 |
| low_minute | 256,961 | -0.6 / 1.31 | +1.4 / 1.04 | +1.3 / 0.71 | +4.3* / 0.39 | +7.2* / 0.27 | +8.4* / 0.05 | -0.2 / 1.00 | +0.2 / 1.21 | +1.8 / 0.90 |
| rookie | 234,037 | +0.1 / 1.21 | +2.9* / 0.93 | +2.5 / 0.65 | +5.0* / 0.30 | +6.1* / 0.27 | +5.7* / 0.10 | -0.1 / 0.99 | -0.8 / 1.29 | +0.4 / 0.94 |
| starter_heavy | 31,323 | +0.7 / 1.41 | +0.3 / 1.12 | -0.3 / 0.75 | +3.2 / -0.33 | +23.4* / -0.27 | +13.0* / -0.44 | -8.1* / 1.40 | +0.9 / 1.27 | +7.2* / 0.71 |
| traded | 130,703 | -2.3* / 1.39 | -0.0 / 1.01 | -1.2 / 0.78 | +0.7 / 0.51 | -0.9 / 0.32 | +7.9* / 0.02 | -3.2* / 1.03 | -2.0 / 1.22 | +0.7 / 0.86 |

**outer_gold_2023_25, offense_only: arm − `darko_dpm` Δvar_mse (game CI) and blend weight on arm**

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 418,479 | +0.7 / 1.43 | +1.3* / 1.25 | +4.7* / 0.22 | +5.0* / 0.24 | +7.7* / 0.17 | +8.7* / -0.25 | +1.5* / 1.13 | +1.6* / 1.56 | +3.2* / 1.15 |
| bench_heavy | 139,673 | +0.8 / 1.32 | +1.9 / 1.18 | +3.3 / 0.56 | +4.1* / 0.74 | +4.6* / 0.70 | +3.5 / 0.48 | +3.3* / 1.04 | +1.0 / 1.36 | +4.0* / 1.00 |
| blowout | 43,730 | -1.8 / 0.93 | -1.8 / 0.87 | +5.6 / 0.24 | +9.9* / 0.32 | +8.4* / 0.33 | +9.9* / 0.22 | +2.9 / 0.64 | +1.1 / 0.87 | +4.2* / 0.58 |
| clutch | 5,400 | -4.7 / -0.58 | -2.4 / -0.58 | +6.7 / 0.25 | +12.1 / -0.29 | -1.4 / 0.68 | +4.3 / 0.63 | -0.1 / -0.57 | +3.1 / -1.04 | -2.2 / -0.54 |
| def_specialist | 134,288 | +1.0 / 1.97 | +1.7 / 1.71 | +5.0* / 0.02 | +5.2* / -0.15 | +6.9* / 0.00 | +8.0* / -0.57 | +1.7 / 1.54 | +0.1 / 2.30 | +2.7* / 1.63 |
| established | 184,442 | +0.3 / 1.61 | +0.6 / 1.38 | +3.4* / 0.30 | +3.3* / 0.11 | +10.9* / -0.16 | +9.6* / -0.59 | -0.2 / 1.24 | +1.8* / 1.72 | +3.4* / 1.30 |
| low_minute | 256,961 | +0.2 / 1.42 | +0.9 / 1.26 | +2.7* / 0.47 | +4.4* / 0.55 | +5.1* / 0.50 | +8.2* / -0.02 | +1.7* / 1.11 | +1.8* / 1.45 | +3.6* / 1.09 |
| rookie | 234,037 | +1.3 / 1.27 | +2.3* / 1.12 | +5.6* / 0.16 | +5.8* / 0.32 | +3.9* / 0.50 | +5.8* / 0.07 | +3.4* / 1.01 | +1.4* / 1.43 | +3.1* / 1.03 |
| starter_heavy | 31,323 | -0.7 / 1.91 | -1.0 / 1.61 | +2.4 / -0.35 | +5.1 / -1.13 | +22.6* / -1.16 | +12.9* / -1.20 | -2.1 / 1.48 | +1.7 / 2.48 | +6.2* / 1.55 |
| traded | 130,703 | -1.3 / 1.36 | -0.7 / 1.17 | +3.4 / 0.55 | +3.0* / 0.72 | +2.7 / 0.55 | +7.7* / 0.01 | +0.4 / 1.03 | +0.6 / 1.38 | +2.6* / 1.01 |

**outer_gold_2023_25, defense_only: arm − `darko_dpm` Δvar_mse (game CI) and blend weight on arm**

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 418,479 | -2.1* / 2.07 | -0.8* / 1.92 | +2.0* / -0.26 | -0.4 / 0.92 | +2.2 / 0.61 | -0.7 / 0.92 | -4.4* / 1.69 | -2.2* / 1.90 | -2.5* / 1.39 |
| bench_heavy | 139,673 | -2.1* / 0.80 | +0.4 / 0.29 | -0.3 / 0.45 | +2.6* / 0.11 | +0.1 / 0.48 | -0.1 / 0.50 | -4.4* / 1.14 | -3.0* / 1.24 | -3.5* / 0.79 |
| blowout | 43,730 | -4.5* / 2.18 | -3.9* / 2.17 | +2.4 / -0.10 | +1.5 / 0.49 | +2.3 / 0.51 | -4.3 / 1.03 | -5.9* / 1.66 | -3.3* / 1.97 | -3.0 / 1.28 |
| clutch | 5,400 | +2.7 / 5.86 | +5.0 / 5.48 | -19.1* / -0.51 | +0.5 / 2.38 | +4.0 / 1.49 | -8.9 / 3.32 | +0.2 / 3.79 | -6.8 / 5.86 | -13.8* / 4.81 |
| def_specialist | 134,288 | -1.8* / 1.85 | -1.3 / 1.86 | +4.3* / -0.50 | -0.4 / 0.88 | +3.1 / 0.43 | +0.2 / 0.68 | -3.6* / 1.49 | -1.5 / 1.46 | -1.5 / 0.94 |
| established | 184,442 | -0.9 / 2.75 | -0.3 / 2.72 | +3.3* / -0.68 | -0.3 / 1.37 | +4.2 / 0.65 | +0.9 / 1.02 | -2.8* / 2.04 | -1.4 / 2.12 | -0.7 / 1.60 |
| low_minute | 256,961 | -2.2* / 1.64 | -0.9 / 1.46 | +1.3 / -0.01 | +0.8 / 0.58 | +2.1 / 0.54 | -0.2 / 0.72 | -3.6* / 1.37 | -2.4* / 1.65 | -2.9* / 1.18 |
| rookie | 234,037 | -2.1* / 1.46 | -0.1 / 1.10 | +0.2 / 0.11 | +0.7 / 0.54 | +0.6 / 0.58 | -1.9 / 0.84 | -4.6* / 1.37 | -2.9* / 1.72 | -4.4* / 1.25 |
| starter_heavy | 31,323 | +0.8 / 3.67 | +0.6 / 3.72 | -2.8 / -0.80 | -2.2 / 2.08 | +0.7 / 0.86 | -0.8 / 1.50 | -6.6* / 2.67 | -1.8 / 2.20 | -0.1 / 2.02 |
| traded | 130,703 | -3.0* / 2.08 | -1.4 / 1.95 | -2.5 / 0.17 | -2.0 / 1.21 | -4.4* / 1.24 | -1.9 / 1.18 | -5.9* / 1.87 | -3.2* / 2.24 | -3.1* / 1.41 |

**silver_2025_26, total: arm − `darko_dpm` Δvar_mse (game CI) and blend weight on arm**

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 210,318 | -0.6 / 1.04 | +1.8 / 0.83 | +0.0 / 0.66 | +0.1 / 0.41 | +8.3* / 0.28 | +9.4* / 0.11 | -0.2 / 0.80 | -1.6 / 1.05 | +0.1 / 0.73 |
| bench_heavy | 106,751 | -1.2 / 1.09 | +1.3 / 0.88 | -3.9 / 0.84 | +0.4 / 0.61 | +5.6 / 0.49 | +9.3* / 0.34 | -1.5 / 0.90 | -2.0 / 1.08 | -1.4 / 0.83 |
| blowout | 24,345 | -2.7 / 0.69 | -0.9 / 0.55 | -0.7 / 0.54 | +2.1 / 0.46 | +9.3 / 0.30 | +21.6* / 0.08 | +0.1 / 0.42 | +1.7 / 0.32 | +4.8 / 0.27 |
| clutch | 2,701 | -11.1 / -0.22 | -6.9 / -0.56 | -20.6 / 1.18 | -19.8 / 1.51 | -17.5 / 1.01 | +4.0 / 0.74 | -10.9 / -0.33 | -6.5 / -0.52 | -6.5 / -0.34 |
| def_specialist | 66,607 | -2.0 / 1.34 | -0.4 / 1.16 | +0.2 / 0.69 | -2.0 / 0.40 | +9.0* / 0.29 | +4.4 / 0.12 | -1.1 / 0.98 | -4.0* / 1.26 | -0.6 / 0.73 |
| established | 83,167 | -2.4 / 1.29 | -0.7 / 1.08 | +1.1 / 0.62 | -4.0 / 0.38 | +3.6 / 0.33 | +1.8 / 0.11 | -2.3 / 0.93 | -2.1 / 1.11 | +1.4 / 0.70 |
| low_minute | 157,805 | -1.1 / 1.03 | +1.6 / 0.79 | -3.0 / 0.76 | -1.5 / 0.53 | +2.8 / 0.46 | +7.2* / 0.25 | -1.3 / 0.81 | -1.7 / 0.99 | -0.3 / 0.72 |
| rookie | 127,151 | +0.6 / 0.89 | +3.5* / 0.67 | -0.7 / 0.68 | +2.1 / 0.42 | +10.8* / 0.25 | +12.9* / 0.11 | +1.3 / 0.71 | -1.3 / 1.00 | -0.8 / 0.76 |
| starter_heavy | 3,819 | -4.2 / 1.08 | -8.1* / 1.36 | +13.1 / 0.00 | +13.8 / -0.39 | +25.3 / -0.41 | +4.8 / -0.12 | +5.3 / 0.28 | +1.0 / 0.66 | +3.7 / 0.36 |
| traded | 51,482 | +0.7 / 0.79 | +6.1* / 0.41 | -6.7 / 0.87 | -1.7 / 0.60 | +1.8 / 0.45 | +11.5* / 0.21 | -0.7 / 0.69 | -1.3 / 0.87 | -2.1 / 0.71 |

**silver_2025_26, offense_only: arm − `darko_dpm` Δvar_mse (game CI) and blend weight on arm**

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 210,318 | +0.5 / 1.24 | +1.2 / 1.10 | +2.7 / 0.28 | +4.2* / 0.57 | +8.5* / 0.41 | +10.4* / 0.07 | +1.5 / 1.00 | -0.3 / 1.37 | +2.7* / 0.98 |
| bench_heavy | 106,751 | +0.3 / 1.15 | +1.2 / 1.04 | +0.4 / 0.71 | +5.1* / 0.71 | +6.5* / 0.67 | +10.5* / 0.41 | +0.7 / 0.99 | -0.6 / 1.18 | +2.6 / 0.88 |
| blowout | 24,345 | -1.2 / 0.66 | -0.9 / 0.62 | +2.0 / 0.44 | +6.2 / 0.40 | +8.5 / 0.29 | +16.2* / 0.16 | +3.8 / 0.40 | -0.3 / 0.61 | +4.7 / 0.35 |
| clutch | 2,701 | -7.5 / -0.16 | -4.0 / -0.26 | -16.3 / 1.59 | -10.2 / 1.42 | -28.4 / 1.59 | -1.8 / 0.69 | -5.2 / -0.21 | -8.2 / -0.05 | -1.2 / -0.29 |
| def_specialist | 66,607 | +1.8 / 1.79 | +2.5 / 1.60 | +0.3 / 0.22 | +1.3 / 0.65 | +6.8* / 0.52 | +4.7 / -0.05 | +3.1* / 1.43 | -1.5 / 2.12 | +4.3* / 1.44 |
| established | 83,167 | +0.4 / 1.57 | +0.8 / 1.39 | +2.3 / 0.22 | -0.0 / 0.67 | +5.9* / 0.32 | +4.8 / -0.16 | +0.8 / 1.23 | +0.3 / 1.72 | +4.6* / 1.22 |
| low_minute | 157,805 | +0.5 / 1.19 | +1.1 / 1.07 | +1.7 / 0.43 | +4.0* / 0.68 | +6.3* / 0.56 | +9.7* / 0.23 | +1.1 / 0.97 | -0.4 / 1.28 | +2.9* / 0.93 |
| rookie | 127,151 | +1.2 / 0.99 | +2.4* / 0.88 | +2.5 / 0.32 | +5.3* / 0.52 | +7.9* / 0.46 | +11.0* / 0.21 | +3.0* / 0.80 | -0.7 / 1.14 | +1.7 / 0.82 |
| starter_heavy | 3,819 | -6.0* / 1.55 | -7.4* / 1.36 | +5.2 / -0.75 | +3.2 / -1.15 | +12.4 / -1.12 | +2.3 / -0.86 | -3.3 / 1.11 | +3.1 / 1.69 | +0.5 / 1.28 |
| traded | 51,482 | -0.1 / 1.04 | +1.1 / 0.92 | +0.9 / 0.69 | +4.5 / 0.78 | +6.1* / 0.63 | +10.9* / 0.37 | +0.6 / 0.84 | -0.7 / 1.09 | +0.0 / 0.86 |

**silver_2025_26, defense_only: arm − `darko_dpm` Δvar_mse (game CI) and blend weight on arm**

| Regime | Poss. | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| all | 210,318 | -2.5* / 2.11 | -1.1 / 1.88 | +0.6 / -0.20 | -3.8* / 1.16 | +1.1 / 0.70 | -1.0 / 1.06 | -3.9* / 1.87 | -1.7* / 1.83 | -2.7* / 1.25 |
| bench_heavy | 106,751 | -2.1* / 1.20 | -0.4 / 0.93 | -3.3 / 0.51 | -3.0 / 0.79 | +0.8 / 0.53 | +0.1 / 0.60 | -3.4* / 1.23 | -2.3* / 1.29 | -4.2* / 1.01 |
| blowout | 24,345 | -4.5* / 2.22 | -3.0 / 2.03 | +1.3 / -0.05 | -0.9 / 0.83 | -0.4 / 0.73 | +2.7 / 0.52 | -7.5* / 2.10 | -0.7 / 1.44 | -2.7 / 1.17 |
| clutch | 2,701 | -4.3 / 6.24 | -4.0 / 6.30 | -4.0 / -1.40 | -10.2 / 3.17 | +13.0 / 0.87 | +9.0 / 1.88 | -6.2 / 4.88 | +2.0 / 3.26 | -3.9 / 2.67 |
| def_specialist | 66,607 | -4.8* / 2.43 | -3.7* / 2.32 | +1.1 / -0.24 | -5.3* / 1.24 | +2.2 / 0.58 | -3.2 / 1.08 | -5.7* / 2.00 | -3.3* / 1.89 | -5.6* / 0.76 |
| established | 83,167 | -3.7* / 3.03 | -2.6* / 2.72 | +1.1 / -0.48 | -5.5* / 1.51 | -2.1 / 0.91 | -5.0* / 1.55 | -4.4* / 2.42 | -2.7* / 2.29 | -3.3 / 1.31 |
| low_minute | 157,805 | -2.9* / 2.12 | -1.0 / 1.80 | -1.8 / 0.07 | -5.1* / 1.19 | -1.7 / 0.84 | -2.1 / 1.10 | -4.7* / 1.89 | -1.8* / 1.78 | -3.2* / 1.25 |
| rookie | 127,151 | -1.5 / 1.52 | +0.5 / 1.23 | +0.0 / 0.00 | -2.1 / 0.91 | +2.8 / 0.56 | +1.8 / 0.66 | -2.8* / 1.44 | -1.6 / 1.55 | -3.7* / 1.21 |
| starter_heavy | 3,819 | +1.1 / 4.59 | -1.1 / 4.34 | +6.3 / -2.38 | +8.9 / 2.16 | +14.4 / 1.08 | +0.4 / 2.37 | +8.2* / 3.18 | -2.8 / 4.62 | +4.0 / 0.68 |
| traded | 51,482 | -0.8 / 1.76 | +3.0* / 1.21 | -6.2* / 0.71 | -5.1 / 1.30 | -4.3 / 1.43 | -0.1 / 1.13 | -4.0* / 1.92 | -1.9 / 2.02 | -2.4 / 1.29 |

**Level-free blend weights** (post hoc, computed exactly from the committed JSON fields; see Errata). Each cell is the registered weight, then the level-free weight.

**Gold, regime `all`: weight on arm in a two-way blend with `darko_dpm` (registered / level-free)**

| Role | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| total | 1.26 / 0.46 | 0.97 / 0.16 | 0.64 / 0.39 | 0.19 / 0.30 | 0.14 / 0.28 | -0.07 / 0.27 | 0.99 / 0.57 | 1.21 / 0.53 | 0.89 / 0.36 |
| offense_only | 1.43 / 0.32 | 1.25 / 0.25 | 0.22 / 0.22 | 0.24 / 0.15 | 0.17 / 0.13 | -0.25 / 0.17 | 1.13 / 0.24 | 1.56 / 0.05 | 1.15 / -0.08 |
| defense_only | 2.07 / 1.32 | 1.92 / 0.84 | -0.26 / 0.35 | 0.92 / 0.55 | 0.61 / 0.40 | 0.92 / 0.57 | 1.69 / 1.20 | 1.90 / 1.19 | 1.39 / 0.87 |

**Silver, regime `all`: weight on arm in a two-way blend with `darko_dpm` (registered / level-free)**

| Role | `epm_v2` | `ei_daily` | `lebron` | `openrapm` | `pipm_classic` | `bpm_bpm2` | `xpm` | `current_pulse` | `arc` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| total | 1.04 / 0.60 | 0.83 / 0.25 | 0.66 / 0.50 | 0.41 / 0.50 | 0.28 / 0.30 | 0.11 / 0.26 | 0.80 / 0.52 | 1.05 / 0.75 | 0.73 / 0.50 |
| offense_only | 1.24 / 0.38 | 1.10 / 0.28 | 0.28 / 0.33 | 0.57 / 0.25 | 0.41 / 0.10 | 0.07 / 0.13 | 1.00 / 0.26 | 1.37 / 0.58 | 0.98 / 0.08 |
| defense_only | 2.11 / 1.32 | 1.88 / 0.88 | -0.20 / 0.45 | 1.16 / 0.78 | 0.70 / 0.45 | 1.06 / 0.60 | 1.87 / 1.24 | 1.83 / 0.97 | 1.25 / 0.80 |

**Reading (Inferred unless stated).**
- **Offense vs. defense.**
  - The main disagreement between paradigms is on defense. On defense-only `var_mse`, `xpm`, `arc`, `epm_v2` and `current_pulse` beat `darko_dpm` in both cohorts.
  - The level-free blend weights exceed 1 in both cohorts only for `epm_v2` (1.32) and `xpm` (1.20–1.24). `current_pulse` is 1.19 Gold and 0.97 Silver; `arc` is 0.87 and 0.80.
  - On offense, DARKO is not significantly beaten by any arm.
  - Most of the second group's total `var_mse` deficit is offensive. For example, Gold `pipm_classic` is +7.7 on offense against +2.2 on defense, and `openrapm` +5.0 against −0.4.
  - Their level-free total-signal blend weights against DARKO are still 0.26–0.50 (for example, `lebron` 0.39–0.50 and `openrapm` 0.30–0.50): individually worse, but not redundant. Every arm earns a level-free weight of 0.16–0.75 against DARKO on the total signal.
- **Rookies, low-minute players and trades.**
  - On traded-player possessions in Gold, `xpm` (−3.2) and `epm_v2` (−2.3) beat DARKO, with intervals below 0, and most other gaps shrink. Silver does not replicate this: `ei_daily` (+6.1) and `bpm_bpm2` (+11.5) widen there.
  - In Gold, the `pipm_classic`, `bpm_bpm2` and `lebron` deficits are smaller on `bench_heavy`, `rookie` and `low_minute` possessions, where prior information dominates. `openrapm`'s deficit is unchanged.
- **Defensive specialists.** Possessions facing a high-stocks defender mostly mirror `all`, with two exceptions.
  - `lebron`'s deficit roughly doubles (Gold total +7.1 vs +3.1; defense-only +4.3 vs +2.0).
  - In Silver, the defense-only advantage over DARKO widens for `epm_v2`, `openrapm`, `xpm` and `arc` (to −4.8 through −5.7). That is not seen in Gold.
- **Lineup context.**
  - `starter_heavy` lineups widen the box-composite gaps: `pipm_classic` +23.4, `bpm_bpm2` +13.0 and `arc` +7.2 against DARKO in Gold. `xpm` (−8.1) is the only arm significantly better there. This is the regular-season analogue of the playoff level problem (#403).
  - `clutch` possessions (5,400 Gold, 2,701 Silver) are too few for stable readings. Their blend weights swing outside [−1, 2].
- **Playoffs.** See the leaderboard above. In the playoffs the ensemble tests below are inconclusive or adverse.

## Leak-free meta-ensemble and residual orthogonality

Weights are fit once on 2021–23 data before 2023-07-01, then applied unchanged:
- **Possessions:** unit-weight OLS of the context-adjusted outcome on an intercept plus each member's offense and defense signals, over 418,731 development possessions.
- **Games:** OLS of the margin on an intercept plus each member's raw projected margin, over the 2,460 walk-forward development games.

The registered tests are:
- **Increment:** `base+X − base`, with base = `darko_dpm` + `epm_v2`.
- **Unique:** `all − all−X`.
- **Gain:** `all − base`.

Bold marks a game-clustered interval that excludes 0. Week-clustered intervals, all dev weights and the in-sample dev MSE are in `analysis.development` and the JSON.

As a consistency check, each `single:X` projected-game MSE equals the square of that arm's M11 projected RMSE (e.g. `xpm` 13.990² = 195.72). That holds because both are OLS heads on the same development games.

**outer_gold_2023_25: increments `base+X − base`** (game-clustered; week in JSON)

| X | Possession ΔMSE | Possession Δvar_mse | Projected-game Δmargin MSE |
| --- | ---: | ---: | ---: |
| `arc` | **-1.06 [-1.53, -0.61]** | **-0.88 [-1.31, -0.46]** | +0.06 [-0.01, +0.13] |
| `bpm_bpm2` | **-0.67 [-1.17, -0.20]** | **-0.76 [-1.25, -0.29]** | **-1.79 [-2.53, -1.05]** |
| `current_pulse` | -0.22 [-0.53, +0.10] | -0.12 [-0.42, +0.19] | +0.08 [-0.03, +0.20] |
| `ei_daily` | +0.06 [-0.12, +0.25] | **+0.19 [+0.05, +0.34]** | **-0.28 [-0.53, -0.03]** |
| `lebron` | **-1.71 [-2.38, -1.04]** | **-1.75 [-2.43, -1.08]** | **-2.10 [-3.21, -1.02]** |
| `openrapm` | **-1.46 [-2.24, -0.68]** | **-1.38 [-2.15, -0.60]** | **-2.16 [-3.39, -0.90]** |
| `pipm_classic` | **-0.42 [-0.67, -0.19]** | **-0.44 [-0.69, -0.21]** | **-0.13 [-0.21, -0.06]** |
| `xpm` | **-2.07 [-2.65, -1.51]** | **-2.14 [-2.72, -1.58]** | **-1.61 [-2.70, -0.53]** |

**outer_gold_2023_25: unique signal `all − all−X`**

| X | Possession ΔMSE | Possession Δvar_mse | Projected-game Δmargin MSE |
| --- | ---: | ---: | ---: |
| `arc` | **-0.45 [-0.76, -0.13]** | **-0.36 [-0.63, -0.07]** | +0.19 [-0.12, +0.51] |
| `bpm_bpm2` | +0.01 [-0.25, +0.24] | +0.03 [-0.23, +0.26] | **-0.20 [-0.33, -0.09]** |
| `current_pulse` | -0.15 [-0.48, +0.19] | -0.13 [-0.46, +0.21] | +0.03 [-0.01, +0.07] |
| `darko_dpm` | -1.09 [-2.21, +0.04] | +0.01 [-0.94, +0.98] | -0.02 [-0.15, +0.11] |
| `ei_daily` | +0.26 [-0.01, +0.55] | **+0.32 [+0.06, +0.59]** | +0.03 [-0.06, +0.12] |
| `epm_v2` | -0.06 [-0.26, +0.15] | +0.00 [-0.18, +0.18] | +0.16 [-0.10, +0.45] |
| `lebron` | -0.15 [-0.41, +0.08] | -0.16 [-0.41, +0.08] | -0.03 [-0.16, +0.10] |
| `openrapm` | +0.10 [-0.25, +0.47] | +0.11 [-0.23, +0.49] | +0.38 [-0.36, +1.20] |
| `pipm_classic` | +0.06 [-0.14, +0.27] | +0.07 [-0.14, +0.27] | +0.04 [-0.27, +0.35] |
| `xpm` | **-0.97 [-1.36, -0.61]** | **-0.96 [-1.33, -0.60]** | -0.39 [-0.87, +0.06] |

`all − base`: possession **-3.31 [-4.45, -2.19]**, var_mse **-3.05 [-4.16, -2.00]**, projected game **-2.35 [-3.90, -0.80]**

**outer_gold_2023_25: dev-scaled single arms and ensembles**

| Set | Possession MSE | var_mse | Proj. margin MSE |
| --- | ---: | ---: | ---: |
| `all` | 14,251.69 | 14,251.66 | 194.17 |
| `single:xpm` | 14,254.39 | 14,252.58 | 195.72 |
| `base` | 14,255.00 | 14,254.71 | 196.52 |
| `single:darko_dpm` | 14,255.71 | 14,255.14 | 197.71 |
| `single:current_pulse` | 14,257.68 | 14,256.08 | 197.56 |
| `single:epm_v2` | 14,257.85 | 14,255.63 | 196.58 |
| `single:arc` | 14,258.66 | 14,257.52 | 196.87 |
| `single:openrapm` | 14,259.45 | 14,259.12 | 196.27 |
| `single:lebron` | 14,261.86 | 14,259.04 | 197.55 |
| `single:ei_daily` | 14,262.13 | 14,257.19 | 198.42 |
| `single:bpm_bpm2` | 14,262.67 | 14,259.72 | 195.45 |
| `single:pipm_classic` | 14,262.86 | 14,260.89 | 206.20 |

**silver_2025_26: increments `base+X − base`** (game-clustered; week in JSON)

| X | Possession ΔMSE | Possession Δvar_mse | Projected-game Δmargin MSE |
| --- | ---: | ---: | ---: |
| `arc` | **-1.13 [-1.83, -0.41]** | -0.64 [-1.26, +0.02] | +0.10 [-0.03, +0.24] |
| `bpm_bpm2` | -0.46 [-1.15, +0.23] | **-0.83 [-1.51, -0.17]** | **-3.18 [-4.31, -2.05]** |
| `current_pulse` | -0.05 [-0.55, +0.44] | **+0.50 [+0.07, +0.91]** | +0.13 [-0.05, +0.29] |
| `ei_daily` | -0.19 [-0.46, +0.08] | +0.18 [-0.03, +0.40] | **-0.44 [-0.84, -0.05]** |
| `lebron` | **-2.40 [-3.33, -1.43]** | **-2.25 [-3.18, -1.30]** | **-2.64 [-4.33, -0.97]** |
| `openrapm` | **-4.24 [-6.07, -2.52]** | **-3.60 [-5.36, -1.86]** | **-6.38 [-9.01, -3.81]** |
| `pipm_classic` | -0.18 [-0.50, +0.14] | **-0.36 [-0.67, -0.04]** | **-0.19 [-0.30, -0.07]** |
| `xpm` | **-1.52 [-2.30, -0.75]** | **-1.93 [-2.69, -1.15]** | **-3.57 [-5.25, -1.94]** |

**silver_2025_26: unique signal `all − all−X`**

| X | Possession ΔMSE | Possession Δvar_mse | Projected-game Δmargin MSE |
| --- | ---: | ---: | ---: |
| `arc` | -0.26 [-0.70, +0.19] | -0.12 [-0.54, +0.29] | +0.07 [-0.50, +0.65] |
| `bpm_bpm2` | +0.14 [-0.20, +0.49] | +0.19 [-0.15, +0.53] | **-0.21 [-0.39, -0.02]** |
| `current_pulse` | +0.24 [-0.26, +0.73] | +0.44 [-0.02, +0.90] | +0.04 [-0.02, +0.09] |
| `darko_dpm` | **-2.72 [-4.97, -0.53]** | +0.89 [-0.54, +2.24] | +0.09 [-0.10, +0.31] |
| `ei_daily` | +0.09 [-0.38, +0.57] | +0.37 [-0.01, +0.77] | -0.03 [-0.17, +0.10] |
| `epm_v2` | -0.05 [-0.35, +0.23] | +0.06 [-0.19, +0.32] | +0.36 [-0.08, +0.79] |
| `lebron` | -0.21 [-0.57, +0.13] | -0.17 [-0.53, +0.17] | **+0.25 [+0.06, +0.47]** |
| `openrapm` | **-1.35 [-2.26, -0.47]** | **-1.11 [-1.98, -0.27]** | **-2.29 [-3.84, -0.71]** |
| `pipm_classic` | +0.05 [-0.20, +0.30] | +0.06 [-0.18, +0.32] | +0.02 [-0.43, +0.45] |
| `xpm` | -0.36 [-0.99, +0.25] | -0.43 [-1.05, +0.16] | **-1.12 [-1.94, -0.32]** |

`all − base`: possession **-5.01 [-7.12, -3.11]**, var_mse **-3.64 [-5.47, -1.89]**, projected game **-7.19 [-9.83, -4.51]**

**silver_2025_26: dev-scaled single arms and ensembles**

| Set | Possession MSE | var_mse | Proj. margin MSE |
| --- | ---: | ---: | ---: |
| `all` | 14,277.67 | 14,277.48 | 207.76 |
| `base` | 14,282.68 | 14,281.12 | 214.96 |
| `single:openrapm` | 14,282.91 | 14,281.96 | 208.32 |
| `single:darko_dpm` | 14,284.54 | 14,282.18 | 216.93 |
| `single:xpm` | 14,286.44 | 14,280.62 | 210.56 |
| `single:current_pulse` | 14,286.84 | 14,282.29 | 216.03 |
| `single:epm_v2` | 14,287.88 | 14,282.02 | 214.98 |
| `single:arc` | 14,288.06 | 14,284.00 | 215.63 |
| `single:lebron` | 14,288.38 | 14,284.38 | 215.32 |
| `single:ei_daily` | 14,291.42 | 14,283.74 | 217.65 |
| `single:bpm_bpm2` | 14,294.17 | 14,286.69 | 210.23 |
| `single:pipm_classic` | 14,294.35 | 14,288.96 | 224.71 |

**outer_gold_2023_25_playoffs: increments `base+X − base`** (game-clustered; week in JSON)

| X | Possession ΔMSE | Possession Δvar_mse |
| --- | ---: | ---: |
| `arc` | **+3.52 [+1.68, +5.21]** | +0.87 [-0.73, +2.45] |
| `bpm_bpm2` | **-3.74 [-5.49, -1.93]** | -1.23 [-2.79, +0.40] |
| `current_pulse` | **+1.29 [+0.21, +2.33]** | +0.42 [-0.58, +1.39] |
| `ei_daily` | **+2.17 [+1.26, +3.05]** | +0.34 [-0.36, +1.06] |
| `lebron` | **-4.64 [-7.27, -2.12]** | **-2.61 [-5.32, -0.10]** |
| `openrapm` | **-4.43 [-8.06, -1.10]** | -1.52 [-4.87, +1.55] |
| `pipm_classic` | **-0.89 [-1.59, -0.24]** | -0.61 [-1.30, +0.06] |
| `xpm` | **-2.32 [-4.50, -0.28]** | -1.28 [-3.40, +0.63] |

**outer_gold_2023_25_playoffs: unique signal `all − all−X`**

| X | Possession ΔMSE | Possession Δvar_mse |
| --- | ---: | ---: |
| `arc` | **+3.46 [+2.01, +4.94]** | +0.56 [-0.65, +1.64] |
| `bpm_bpm2` | -0.46 [-1.49, +0.55] | -0.66 [-1.67, +0.35] |
| `current_pulse` | +0.00 [-1.31, +1.24] | -0.48 [-1.76, +0.75] |
| `darko_dpm` | **+11.43 [+7.54, +15.34]** | **+3.08 [+0.04, +6.28]** |
| `ei_daily` | **+2.29 [+0.95, +3.64]** | +0.24 [-0.90, +1.41] |
| `epm_v2` | **+2.42 [+1.40, +3.48]** | +0.37 [-0.32, +1.11] |
| `lebron` | **-1.12 [-1.81, -0.44]** | -0.55 [-1.26, +0.14] |
| `openrapm` | -0.83 [-2.26, +0.51] | +0.03 [-1.32, +1.34] |
| `pipm_classic` | -0.35 [-0.93, +0.20] | -0.28 [-0.84, +0.27] |
| `xpm` | +0.86 [-0.61, +2.27] | -0.69 [-1.96, +0.59] |

`all − base`: possession -0.88 [-5.35, +3.49], var_mse -2.76 [-7.15, +1.35]

**silver_2025_26_playoffs: increments `base+X − base`** (game-clustered; week in JSON)

| X | Possession ΔMSE | Possession Δvar_mse |
| --- | ---: | ---: |
| `arc` | +1.60 [-1.03, +4.31] | -0.89 [-3.14, +1.35] |
| `bpm_bpm2` | **-4.23 [-6.87, -1.60]** | -2.19 [-4.64, +0.21] |
| `current_pulse` | **+2.57 [+1.00, +4.14]** | +1.38 [-0.26, +2.93] |
| `ei_daily` | **+1.27 [+0.15, +2.37]** | -0.49 [-1.32, +0.32] |
| `lebron` | -1.43 [-4.95, +2.14] | -2.39 [-5.72, +0.97] |
| `openrapm` | -5.16 [-10.38, +0.16] | -2.47 [-7.83, +2.79] |
| `pipm_classic` | -0.37 [-1.29, +0.50] | -0.29 [-1.21, +0.58] |
| `xpm` | **-2.76 [-5.14, -0.31]** | -1.29 [-3.72, +1.08] |

**silver_2025_26_playoffs: unique signal `all − all−X`**

| X | Possession ΔMSE | Possession Δvar_mse |
| --- | ---: | ---: |
| `arc` | +1.23 [-0.31, +2.91] | -1.10 [-2.24, +0.07] |
| `bpm_bpm2` | -0.53 [-1.94, +0.85] | -0.67 [-2.05, +0.71] |
| `current_pulse` | **+2.69 [+1.14, +4.19]** | **+1.68 [+0.20, +3.08]** |
| `darko_dpm` | **+9.84 [+2.78, +16.51]** | -0.97 [-5.72, +3.76] |
| `ei_daily` | **+3.38 [+1.23, +5.45]** | -0.11 [-1.61, +1.34] |
| `epm_v2` | +0.65 [-0.46, +1.77] | **-0.98 [-1.94, -0.03]** |
| `lebron` | **+1.04 [+0.07, +2.01]** | +0.03 [-0.76, +0.79] |
| `openrapm` | -1.38 [-3.96, +1.22] | -0.13 [-2.71, +2.47] |
| `pipm_classic` | **-0.63 [-1.23, -0.07]** | -0.08 [-0.58, +0.43] |
| `xpm` | +0.15 [-2.05, +2.20] | -0.31 [-2.41, +1.62] |

`all − base`: possession +1.42 [-5.65, +8.32], var_mse -2.79 [-8.82, +3.14]

**Reading.**
- **Every gain is in the regular season.** The ten-arm ensemble lowers regular-season error in both cohorts, on possessions and on projected games. In Silver its projected-game gain over base is −7.19 margin MSE (14.66 → 14.41 RMSE), and on point estimates it is also below the best single arm there (`openrapm`, 208.32 vs 207.76; no paired test).
- **Playoffs.** The ensemble does not help in the playoffs. There, adding `arc`, `current_pulse` or `ei_daily` hurts matched MSE in Gold, while the `var_mse` effects are inconclusive. That is a level shift between the development era and the playoffs. It is not explained by the size of the development intercepts, which are among the smallest for these three arms (−1.89, −2.70, −3.30) (Inferred).
- **What adds signal.** Increments come from the arms least correlated with DARKO+EPM v2: `xpm`, `lebron`, `openrapm`, `bpm_bpm2` and `pipm_classic`, plus `arc` on possessions only. `ei_daily` passes only the game rule (−0.28 Gold, −0.44 Silver), and its Gold possession `var_mse` increment is adverse (+0.19 [+0.05, +0.34]).
- **What does not.** `current_pulse` does not add signal. It correlates with `darko_dpm` at 0.96, and its Silver `var_mse` increment is positive (+0.50 [+0.07, +0.91]).
- **Redundancy.** With all ten arms present, most single arms are redundant. Among the non-base arms, only `xpm` (Gold possessions; Silver projected games), `arc` (Gold possessions), `bpm_bpm2` (projected games, both cohorts) and `openrapm` (Silver, every measure) carry unique signal. Of the base arms, `darko_dpm` carries unique Silver possession MSE signal (−2.72 [−4.97, −0.53]) but not `var_mse`. One unique result is adverse: `lebron`'s Silver projected-game result (+0.25 [+0.06, +0.47]).

## Promotion verdicts (plan §6, as registered)

An arm is **orthogonal** if it meets either of two conditions:
- **Possessions:** in Gold, the `base+X − base` MSE and `var_mse` intervals both lie below 0, and both Silver point estimates are below 0.
- **Projected games:** in Gold, the interval lies below 0, and the Silver point estimate is below 0.

An arm is **unique** if it is orthogonal and its Gold `all − all−X` interval lies below 0. The base arms (`darko_dpm`, `epm_v2`) are not tested for increments.

| Arm | Possession orthogonal | Game orthogonal | Unique |
| --- | --- | --- | --- |
| `arc` | True | False | True |
| `bpm_bpm2` | True | True | True |
| `current_pulse` | False | False | False |
| `darko_dpm` | False | False | False |
| `ei_daily` | False | True | False |
| `epm_v2` | False | False | False |
| `lebron` | True | True | False |
| `openrapm` | True | True | False |
| `pipm_classic` | True | True | False |
| `xpm` | True | True | True |

| Mechanism | Arm | Ablation gain | Arm orthogonal | Verdict |
| --- | --- | --- | --- | --- |
| 2pa_luck_adjustment | `xpm` | False | True | **test_in_m12** |
| box_adj_teammate_reallocation | `openrapm` | False | True | **test_in_m12** |
| four_model_gbdt_prior_stack | `current_pulse` | False | False | **do_not_promote** |
| full_block_covariance | `current_pulse` | False | False | **do_not_promote** |
| future_margin_stack_tuning | `xpm` | True | True | **promote** |
| luck_adjusted_targets | `xpm` | True | True | **promote** |
| possession_scarcity_action_ev | `arc` | False | True | **test_in_m12** |
| stint_level_kalman_filter | `current_pulse` | True | False | **test_in_m12** |

**What the verdicts mean** (attribution to a single mechanism is Inferred; plan §6):

**Arm-level orthogonality is not mechanism evidence.** Three *test in M12* verdicts follow from the carrying arm's orthogonality alone: the 2PA luck weight, Box Adj and EBV pricing. Each mechanism's own ablation showed no gain. Under #349's falsification rule, M12 must treat these three as unproven, not as weak positives.

- **Promote: luck-adjusted targets and future-margin stack tuning (xPM).** `xpm` is the strongest orthogonal arm. It is significant on every Gold increment and on its Gold unique possession test, and both mechanisms were gains in xPM's own frozen ablations. Evidence against them is weaker but real:
  - `stack-poss`, the possession-tuned stack, is *better* than `xpm` on possession MSE (−1.63 [−2.35, −0.89]), although xPM's orthogonality is strongest on possessions.
  - The `raw` ablation does not replicate in Silver (+0.62 [−0.94, +2.27]).

  The promotion is therefore to *M12 candidate* only. M12 should carry both into its candidate model and test them in a preregistered ablation on a fresh cohort.
- **Test in M12: stint-level Kalman filtering (PULSE).**
  - The filter is a large gain *within* PULSE (`kalman-off` +11.3).
  - But `current_pulse` adds no signal beyond DARKO+EPM v2. DARKO is itself a daily Kalman update over a box prior, and the two arms correlate at 0.96 (signals) and 0.997 (game errors).
  - So the mechanism is already present in the base paradigm rather than new orthogonal signal. M12 should keep a Kalman-type in-season update as a baseline component. A *stint-level* filter needs its own ablation against DARKO's game-level update before M12 relies on it.
- **Test in M12: 2PA luck weight (xPM).** `xpm` is orthogonal, but its own 25%-vs-0% ablation showed no gain. The arm's signal cannot be attributed to the 2PA component.
- **Test in M12: Box Adj (OpenRAPM).**
  - `openrapm` adds signal in both cohorts, and it is the largest non-base unique contributor in Silver.
  - But the Box Adj ablation did not lower both forecast errors in both cohorts.
  - M12 should test Box Adj inside a RAPM-centred component, not assume it.
- **Test in M12: possession-scarcity action EV (ARC).**
  - `arc` adds possession signal and Gold unique possession signal, but no projected-game signal.
  - Its EBV prior shows no significant gain over the box-regression prior (`arc_box_reg`). ARC v2's Gold calibrated difference is −0.95 [−2.44, +0.58] and its demeaned difference +0.32 [−1.21, +1.80] (see Errata: the plan cited the v1 number).
  - Its orthogonal component is therefore more plausibly its activity-pruned multi-season EBV-RAPM structure than EBV pricing itself.
  - ARC's 8-leaf additive explainability remains the reason it is eligible for M12 (#349 maintainer note), separate from accuracy.
- **Do not promote: filter-time full block covariance and the four-model GBDT prior stack (PULSE).** Neither was a gain in PULSE's ablations, and `current_pulse` adds no orthogonal signal. This matches the #349 PULSE note: the leaner ridge+LightGBM prior is preferred.

**Not mechanisms, but findings for M12 (Inferred):**
- **Superseded (#520): see [supplement §6](m11-final-supplement-v1.md#6-updated-m12-interpretation).** **Defense is where models disagree most** and where DARKO's component is weakest. An M12 defensive component should be tested against the `xpm`, `epm_v2` and `arc` defensive signals.
- **A paradigm-diverse ensemble** of daily box-prior models and RAPM- or box-composite models beats every single model in the regular season. M12's baseline to beat should be that leak-free ensemble, not DARKO or EPM alone.
- **Under-confidence.** Every player model's projected-game probabilities are under-confident: the recalibration slope is above 1, so probabilities should move away from 0.5. M12 game heads need a calibration step.

## Errata and deviations (found by independent review after scoring; no rescoring)

The plan, the freeze and the runner are hash-bound, so these are disclosed here rather than edited in place. None changes a registered verdict.

1. **ARC mechanism input (plan §6, `MECHANISMS`, freeze `mechanisms`).**
   - The cited `arc − arc_box_reg` calibrated value, +0.65 [−0.83, +2.06], is the #459 v1 rescore.
   - The bound arm is ARC v2 (`arc-loki-validation-v3.json`). Its Gold value is −0.95 [−2.44, +0.58]; the demeaned value is +0.32 [−1.21, +1.80].
   - Both intervals span 0, so the ablation is still not a gain, and the verdict (*test in M12*) is unchanged. The machine-readable correction is `arc_mechanism_correction` in [supplement v1](m11-final-supplement-v1.json).
2. **Blend slope.**
   - The registered slope (plan §4) runs through the origin on the matched view, so per-arm level differences (#403) bias it.
   - The level-free weights above are post hoc and use no new outcome data. They are computed exactly from the committed fields. With e = `mean_error`, b the registered slope and d = `rms_disagreement`:
     - m_h = (e_ref − e_arm)/2
     - m_r = (e_arm + e_ref)/2
     - h² = d²/4
     - slope = (b·h² − m_h·m_r)/(h² − m_h²)
   - Readings that relied on the registered weights were corrected.
3. **Calibration direction.** A logistic recalibration slope above 1 means *under*-confident probabilities (`team_outcomes.calibration`). The first draft said over-confident; it is corrected above.
4. **Regime `signal_correlation`** (`analysis.cohorts.*.regimes.*.*.versus`) correlates full predictions, including the shared level and context offset. It is therefore inflated relative to plan §4's signal correlation. It is not quoted here. Residual, rating-signal and prediction correlations are published separately in [supplement v1 §1](m11-final-supplement-v1.md). The cohort-level `signal_correlation` matrices and `rms_disagreement` use signals and are unaffected.
5. **Playoff game ensembles and correlations were not computed.** Plan §5 lists playoffs for the tests. Possession tests were run for the playoffs; game-level ensembles and game error correlations cover the regular season only, with about 80–170 playoff games per cohort. They are now published in [supplement v1 §3](m11-final-supplement-v1.md): inconclusive in both cohorts.
6. **Plan §1 wording.** `pipm_classic` and `bpm_bpm2` use M11 v1's −2.0 game replacement (ADR-0065), not the 0 of their own #332 and #338 shared runs. Every arm reproduces its M11 v1 or frontier-validation record exactly.
7. **Plan §4 wording.** M11's registered `rookie` segment (debut date) and `traded` segment (team changes before the possession) use same-season appearance histories. `low_minute` uses only prior-season minutes. The new Original masks use only prior-season box logs and context columns.
8. **Base arms and `unique`.** `orthogonality()` marks a base arm `unique` on the Gold `all − all−X` test alone, because base arms are never tested for increments. Neither base arm is unique in Gold, so no verdict is affected.
9. **Starter counts** (123, 129, 141 players with at least 28 minutes per appearance in 2024–25, 2023–24 and 2022–23) were computed from the pinned box logs with `prior_profiles`. They are not in the committed JSON.
10. **Smoke run before r2.** Before the r2 re-freeze, the fixed `analysis` code ran once on Silver only (development, Silver regular season and Silver playoffs) to check it completed. Its output was deleted unread, and only completion was observed. The r1 row above, ADR-0072 and the freeze `amendments` text say no analysis output existed. That is true of r1, but not of this smoke run.

## Falsification and limitations

- **What this study cannot show.** It cannot confirm anything. Both cohorts were inspected, and xPM v2 and ARC v2 are outcome-informed. The meta-ensemble weights are leak-free, but the arms' own hyperparameters were often selected on the same 2021–23 development period, which biases toward *no* out-of-sample gain (plan §7).
- **Level bias.** The `context_matched` primary carries per-arm level bias (#403). `var_mse`, the calibrated view and the ensemble's dev intercept are the level-neutral readings. In the playoffs, the dev intercepts do not transfer.
- **Weights.** OLS weights on collinear signals are unstable, so individual weights are not interpreted. Only prediction-level tests decide anything.
- **Mechanism attribution.** Attribution is Inferred from each arm's own ablation. No mechanism was isolated inside this study.
- **Masks.** The regime masks other than M11's segments are Original definitions without external validation. `clutch` and Silver `starter_heavy` are small.
- **Falsification.** Under #349's rule, every mechanism not promoted above is marked *test in M12* or *do not promote*. None is promoted on theoretical appeal.

## Reproduce

Run from a clean checkout of `132aed6`, with the private data under `data/`. Run the stages serially.

```sh
python -m bil.evaluation.m11_final shared   --data data --benchmark data/processed/m11/issue-349-m11-final/m11
python -m bil.evaluation.m11_final analysis --data data --benchmark data/processed/m11/issue-349-m11-final/m11 \
  --analysis data/processed/m11/issue-349-m11-final/analysis.json
python -m bil.evaluation.m11_final report   --data data --benchmark data/processed/m11/issue-349-m11-final/m11 \
  --analysis data/processed/m11/issue-349-m11-final/analysis.json
```

`shared` and `analysis` call `check()`. It refuses to run if any of the following changed since the freeze's code commit: `src`, the protocol, the context freeze, the plan, or any binding in the manifest.
