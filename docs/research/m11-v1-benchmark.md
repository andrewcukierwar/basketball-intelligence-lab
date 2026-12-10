# M11 v1 six-model benchmark (#348)

[Issue #348](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/348) · [Protocol](m11-benchmark-protocol.md) (#346, #403 amendment) · Freeze manifest [`m11-v1-freeze.json`](m11-v1-freeze.json) · Leaderboard record [`m11-v1-benchmark.json`](m11-v1-benchmark.json) · Runner `bil.evaluation.m11_v1` · ADR-0065

**Evidence class: Experimental.**
- **Exposure.** 2023–25 Gold was previously inspected. 2025–26 Silver is development-exposed (ADR-0051). Every model's own validation has already been scored on these cohorts, so nothing here is fresh confirmatory evidence. No untouched cohort was scored.
- **Retuning.** None. No model was fit, tuned or dropped after scoring. One binding was outcome-informed: the −2.0 game replacement value for `pipm_classic` and `bpm_bpm2`. It follows the protocol text, but it was chosen after the #332 and #338 shared game tables, which used 0, had been seen (ADR-0065). The runner and freeze manifest were committed and reviewed before the first scoring run.

This is the frozen M11 v1 yardstick for Phase 3 (M11a xPM, M11b PULSE, M11c ARC/LOKI; #349).

## What was run

| Step | Commit | Result |
| --- | --- | --- |
| Runner `bil.evaluation.m11_v1` and tests | `38e7ee5`, `daa4bb0`, `30361c0` | Independent pre-freeze review: no blockers; its one acceptance gap (actual-minutes leaderboards) was fixed before the freeze |
| Freeze manifest `m11-v1-freeze.json` | `c4c5ec0` (pinned code commit `30361c0`), pushed before scoring | Every arm's freeze, config hash and rating-artifact digest |
| Shared run (`m11_v1 shared` → `m11_run.run`) | `c4c5ec0`, clean tree | 87 s, 2.0 GiB peak. M9.6 parity errors ≤ 1.4e-14. LEBRON v2 and OpenRAPM v3 native release receipts reproduced. |
| Supplement (`m11_v1 supplement`) | `c4c5ec0` | Reproduces the run's matched and calibrated MSE: gap 0.0 regular season, ≤ 3.6e-12 playoffs |
| Report (`m11_v1 report`) | `c4c5ec0` | `m11-v1-benchmark.json` |

The M11 harness (`m11.py`, `m11_run.py`, `m11_inputs.py`, `m11_ratings.py`) was not edited. `m11_v1` wraps it in three ways, all bound in the freeze manifest:

1. **EPM v2.** `epm_v2` is loaded through `v2_validate.native_heads`. That attaches its native head and the #218 cold proxy, which is its game replacement value (maintainer decision on #348, 2026-12-09; ADR-0062).
2. **PIPM and BPM.** `pipm_classic` and `bpm_bpm2` get their frozen replacement split (−1.7, −0.3) as the cold prior. Game predictions therefore use each frozen model's game replacement value of −2.0, as the protocol requires. Matched possession views never read the cold prior.
3. **References.** `m11_run.REFERENCES` is widened to every arm, so every view and segment carries head-to-head paired intervals.

## Arms and bindings

| Arm | Family | Freeze | Config hash | Rating artifact | Game replacement (total) |
| --- | --- | --- | --- | --- | --- |
| `epm_v2` | EPM v2 (#438) | `epm-freeze-v2.json` | `0745cf52…` | `epm_v2/outer-v1/combined/epm_v2.parquet` `c4b8daba…` | #218 cold proxy per origin |
| `ei_daily` | EPM v1 incumbent (M9.6 replay; continuity) | M9.6 archive `b3cf2c9c…` | `b3cf2c9c…` | M11 rating cache `replay.duckdb` | M9.6 cold pair |
| `darko_dpm` | DARKO (M9.6 v2) | M9.6 archive | `b3cf2c9c…` | M11 rating cache | M9.6 cold pair |
| `lebron` | LEBRON v2 `classic_A`, lag 1 | `lebron-freeze-v2.json` | `cae322cb…` | M11 rating cache | −2.7 |
| `openrapm` | OpenRAPM v3 | `openrapm-freeze-v3.json` | `dd02b9c9…` | `openrapm/v3/asof/<season>` (pinned per partition) | 0 |
| `pipm_classic` | PIPM (#332 documented reference arm) | `pipm-freeze-v1.json` | `0b15f438…` | `pipm-validation-v1/native/pipm_classic.parquet` `c28e5ae0…` | −2.0 |
| `bpm_bpm2` | BPM 2.0 (#338) | `bpm-freeze-v2.json` | `7a81b93b…` | `bpm-validation-v2/native/bpm_bpm2.parquet` `bbf5f00a…` | −2.0 |
| `team_daily`, `hca` | Baselines | M11 #39 team config | — | — | — |

**Freeze status at scoring.** The runner verifies freezes before it scores:
- `bpm-freeze-v2`, `epm-freeze-v2` and `lebron-freeze-v2` pass their own checks.
- `epm_v2`'s export index equals the #438-validated index.
- `pipm-freeze-v1` is historical for the M11 harness only (ADR-0058). Its drift at HEAD is exactly `m11.py`, `m11_run.py` and the protocol, and the runner refuses any other drift. PIPM's rating code and inputs are unchanged.

**Excluded before scoring:** `pipm_refit` (PIPM's second primary arm; `pipm_classic` is the documented reference), `epm_v1_replay` (`ei_daily` is the v1 continuity arm), `lebron-2026` (not in the cache), `lebron_native` (scored only for release parity inside `m11_run`), and the PIPM and BPM ablation arms. Their own validations publish them.

## Cohorts

| Cohort | Possessions | Games | Exposure |
| --- | --- | --- | --- |
| Gold 2023–25 regular season | 418,479 | 2,423 possession / 2,455 team games | Previously inspected |
| Silver 2025–26 regular season | 210,318 | 1,221 / 1,225 | Development-exposed |
| Gold playoffs (held at last regular-season checkpoint) | 26,725 | 165 / 166 | Previously inspected |
| Silver playoffs | 13,678 | 84 / 85 | Development-exposed |
| 2026–27 prospective | — | — | **Not admitted.** No cohort pin, and none of the six models has 2026–27 daily exports. |

All arms score identical possession and game keys. The harness enforces this.

## Primary leaderboard: regular-season possessions, `context_matched`

The primary view is `context_matched` (ADR-0058; #348 decision, option 1). `var_mse` = MSE − mean_error² is co-reported and is level-free. `mean_error` is y − prediction. Lower is better. Arms are sorted by matched MSE.

**Gold 2023–25**

| Arm | Matched MSE | mean_error | bias² | **var_mse** | Calibrated | Free |
| --- | --- | --- | --- | --- | --- | --- |
| `epm_v2` | **14,258.86** | −1.70 | 2.87 | 14,255.99 | 14,258.26 | 14,297.36 |
| `ei_daily` | 14,259.29 | −1.13 | 1.27 | 14,258.02 | 14,262.74 | 14,296.38 |
| `lebron` | 14,263.13 | −2.06 | 4.24 | 14,258.89 | 14,261.68 | 14,303.28 |
| `darko_dpm` | 14,267.50 | −3.43 | 11.74 | **14,255.76** | 14,256.41 | 14,309.92 |
| `openrapm` | 14,274.46 | −3.77 | 14.21 | 14,260.25 | 14,260.40 | 14,315.11 |
| `team_daily` | 14,277.64 | +1.77 | 3.13 | 14,274.50 | 14,277.64 | 14,309.74 |
| `pipm_classic` | 14,283.42 | −4.23 | 17.92 | 14,265.50 | 14,266.91 | 14,327.01 |
| `bpm_bpm2` | 14,293.11 | −5.35 | 28.59 | 14,264.52 | 14,267.61 | 14,338.62 |
| `hca` | 14,293.65 | +1.77 | 3.14 | 14,290.51 | 14,293.65 | 14,322.41 |

**Silver 2025–26**

| Arm | Matched MSE | mean_error | bias² | **var_mse** | Calibrated | Free |
| --- | --- | --- | --- | --- | --- | --- |
| `epm_v2` | **14,283.22** | −0.81 | 0.66 | **14,282.56** | 14,288.26 | 14,322.86 |
| `ei_daily` | 14,285.35 | −0.62 | 0.38 | 14,284.97 | 14,292.18 | 14,324.20 |
| `lebron` | 14,286.07 | −1.69 | 2.86 | 14,283.21 | 14,287.36 | 14,328.08 |
| `darko_dpm` | 14,290.49 | −2.71 | 7.32 | 14,283.17 | 14,285.51 | 14,334.02 |
| `openrapm` | 14,293.43 | −3.18 | 10.11 | 14,283.32 | 14,284.26 | 14,336.26 |
| `pipm_classic` | 14,299.29 | −2.80 | 7.82 | 14,291.47 | 14,298.36 | 14,343.24 |
| `team_daily` | 14,303.83 | +1.85 | 3.41 | 14,300.41 | 14,303.84 | 14,339.04 |
| `bpm_bpm2` | 14,306.67 | −3.76 | 14.14 | 14,292.53 | 14,303.71 | 14,352.01 |
| `hca` | 14,321.57 | +1.84 | 3.40 | 14,318.17 | 14,321.57 | 14,352.93 |

### Head-to-head (paired MSE deltas, `context_matched`)

Each cell is row − column, with the game-clustered 95% interval, then the week-clustered interval. Bold means both intervals exclude 0. The `var_mse` deltas and intervals for all 36 pairs, plus the `context_calibrated` view, are in `head_to_head` in the JSON.

**Gold 2023–25**

| Pair | Matched MSE Δ [game] [week] | var_mse Δ [game] [week] |
| --- | --- | --- |
| `epm_v2 − ei_daily` | −0.43 [−1.23, +0.41] [−1.30, +0.54] | **−2.03** [−2.72, −1.32] [−2.66, −1.37] |
| `epm_v2 − lebron` | **−4.27** [−6.92, −1.65] [−7.44, −1.01] | −2.90 [−5.55, −0.37] [−5.95, +0.29] |
| `epm_v2 − darko_dpm` | **−8.63** [−10.35, −6.90] [−10.44, −6.80] | +0.23 [−0.93, +1.39] [−0.91, +1.45] |
| `epm_v2 − openrapm` | **−15.60** [−18.63, −12.62] [−19.36, −11.87] | **−4.26** [−6.75, −1.83] [−7.25, −1.39] |
| `epm_v2 − pipm_classic` | **−24.56** [−28.73, −20.56] [−32.65, −17.81] | **−9.51** [−12.90, −6.20] [−16.26, −4.05] |
| `epm_v2 − bpm_bpm2` | **−34.25** [−38.50, −29.85] [−39.31, −29.15] | **−8.53** [−11.60, −5.37] [−11.58, −5.40] |
| `ei_daily − darko_dpm` | **−8.21** [−10.36, −6.12] [−10.56, −5.87] | **+2.26** [+0.97, +3.57] [+1.03, +3.57] |
| `ei_daily − lebron` | **−3.84** [−6.71, −0.99] [−7.30, −0.23] | −0.88 [−3.60, +1.84] [−4.12, +2.40] |
| `darko_dpm − lebron` | **+4.37** [+1.51, +7.19] [+0.94, +7.53] | **−3.14** [−5.72, −0.50] [−6.29, −0.11] |
| `lebron − openrapm` | **−11.33** [−14.43, −8.51] [−14.49, −8.20] | −1.36 [−4.16, +1.21] [−4.32, +1.63] |
| `openrapm − pipm_classic` | **−8.96** [−12.44, −5.60] [−16.01, −3.47] | −5.25 [−8.55, −2.07] [−11.97, +0.08] |
| `pipm_classic − bpm_bpm2` | **−9.69** [−13.06, −6.16] [−14.31, −3.87] | +0.98 [−2.15, +4.18] [−4.00, +7.70] |
| `openrapm − team_daily` | −3.17 [−8.74, +2.53] [−9.85, +3.76] | **−14.25** [−17.86, −10.25] [−17.84, −10.48] |
| `pipm_classic − team_daily` | +5.79 [−0.69, +12.49] [−4.45, +17.17] | **−9.00** [−14.00, −4.07] [−15.38, −1.73] |
| `bpm_bpm2 − team_daily` | **+15.48** [+8.25, +22.59] [+7.11, +24.12] | **−9.98** [−14.52, −5.16] [−13.53, −6.49] |

**Silver 2025–26**

| Pair | Matched MSE Δ [game] [week] | var_mse Δ [game] [week] |
| --- | --- | --- |
| `epm_v2 − ei_daily` | **−2.13** [−3.11, −1.10] [−3.43, −0.82] | **−2.41** [−3.37, −1.40] [−3.60, −1.22] |
| `epm_v2 − lebron` | −2.85 [−6.85, +1.02] [−7.93, +1.68] | −0.65 [−4.40, +3.04] [−5.22, +3.37] |
| `epm_v2 − darko_dpm` | **−7.27** [−9.84, −4.51] [−10.31, −4.35] | −0.61 [−2.43, +1.25] [−2.07, +0.92] |
| `epm_v2 − openrapm` | **−10.20** [−15.31, −5.06] [−15.70, −4.24] | −0.76 [−5.14, +3.72] [−4.43, +3.63] |
| `epm_v2 − pipm_classic` | **−16.07** [−21.38, −11.01] [−28.08, −7.68] | **−8.91** [−13.55, −4.19] [−19.27, −1.40] |
| `epm_v2 − bpm_bpm2` | **−23.45** [−29.41, −17.58] [−29.46, −17.74] | **−9.97** [−15.06, −4.91] [−14.21, −5.13] |
| `ei_daily − darko_dpm` | **−5.14** [−8.01, −2.15] [−8.92, −1.60] | +1.80 [−0.18, +3.73] [−0.06, +3.59] |
| `darko_dpm − lebron` | +4.42 [+0.58, +8.22] [−0.58, +8.77] | −0.04 [−3.91, +3.69] [−4.70, +4.00] |
| `lebron − openrapm` | **−7.35** [−11.62, −2.99] [−11.73, −2.21] | −0.11 [−4.16, +4.06] [−3.41, +4.65] |
| `pipm_classic − bpm_bpm2` | −7.38 [−12.29, −2.49] [−13.69, +2.61] | −1.06 [−5.82, +3.64] [−7.80, +9.80] |
| `bpm_bpm2 − team_daily` | +2.85 [−6.03, +11.97] [−7.08, +13.46] | **−7.88** [−14.43, −1.13] [−15.26, −0.91] |

**Reading.**
- **EPM family.** `epm_v2` leads the primary view in both cohorts, and `ei_daily` is second. On matched MSE, `epm_v2` beats every other model in Gold except `ei_daily`, where the interval spans 0. In Silver it beats all but `lebron`. Against `ei_daily` the matched gap is 0.4 in Gold (inconclusive) and 2.1 in Silver.
- **Level bias.** Most of the spread among the other models is the #403 constant level bias from unweighted snapshot centering. bias² ranges from 0.4 (`ei_daily`) to 28.6 (`bpm_bpm2`). On level-free `var_mse`, Gold has a near tie at the top: `darko_dpm` 14,255.76 and `epm_v2` 14,255.99, a gap of +0.23 [−0.93, +1.39]. In Silver, `epm_v2`, `darko_dpm`, `lebron` and `openrapm` sit within 0.8 of each other, with every interval spanning 0.
- **Box-score models.** `pipm_classic` and `bpm_bpm2` trail on `var_mse` too, by about 4–10 against every other model in both cohorts, with game-clustered intervals excluding 0. So their deficit is not only centering bias. Against each other they are indistinguishable on `var_mse` (+0.98 Gold, −1.06 Silver).
- **Calibrated view.** Its reordering (DARKO first in Gold) carries the ADR-0058 composition-drift caveat. It is a secondary diagnostic, not a verdict.

## Team-game leaderboards

The heads are per-arm OLS heads fit on 2021–23 games, so these are level-invariant. Projected minutes is the pregame view. Actual minutes is the oracle diagnostic. The established-only slice is an actual-minutes view with rookies removed and minutes renormalized; the protocol defines no projected established slice.

| Arm | Gold proj. RMSE | Gold proj. log loss | Gold actual RMSE | Gold actual est. RMSE | Silver proj. RMSE | Silver proj. log loss | Silver actual RMSE | Silver actual est. RMSE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `epm_v2` | 14.021 | 0.6054 | 13.932 | **14.004** | 14.662 | 0.6068 | 14.472 | 14.477 |
| `ei_daily` | 14.086 | 0.6078 | 14.006 | 14.080 | 14.753 | 0.6111 | 14.579 | 14.592 |
| `darko_dpm` | 14.061 | 0.6075 | **13.895** | 14.022 | 14.729 | 0.6073 | 14.450 | 14.469 |
| `lebron` | 14.055 | 0.6086 | 14.065 | 14.248 | 14.674 | 0.6032 | 14.536 | 14.679 |
| `openrapm` | 14.010 | 0.6065 | 13.975 | 14.077 | **14.433** | **0.5870** | 14.262 | **14.321** |
| `pipm_classic` | 14.360 | 0.6244 | 14.279 | 14.350 | 14.990 | 0.6160 | 14.795 | 14.797 |
| `bpm_bpm2` | **13.980** | **0.6045** | 13.899 | 14.114 | 14.499 | 0.5936 | **14.232** | 14.420 |
| `team_daily` | 14.091 | 0.6097 | 14.091 | 14.091 | 14.544 | 0.5948 | 14.544 | 14.544 |
| `hca` | 15.735 | 0.6897 | 15.735 | 15.735 | 16.430 | 0.6873 | 16.430 | 16.430 |

Selected paired margin-RMSE intervals (game; week). Bold means both exclude 0.

| Contrast | Gold projected | Silver projected | Gold actual | Silver actual |
| --- | --- | --- | --- | --- |
| `epm_v2 − ei_daily` | **−0.066** [−0.098, −0.035]; [−0.101, −0.030] | **−0.091** [−0.135, −0.050]; [−0.136, −0.044] | **−0.074** | **−0.106** |
| `epm_v2 − team_daily` | −0.071 [−0.165, +0.017] | +0.118 [−0.012, +0.260] | **−0.160** [−0.283, −0.037]; [−0.317, −0.006] | −0.072 |
| `epm_v2 − openrapm` | +0.011 [−0.084, +0.098] | **+0.229** [+0.062, +0.404]; [+0.018, +0.430] | −0.044 | **+0.211** |
| `epm_v2 − bpm_bpm2` | +0.040 [−0.048, +0.123] | **+0.163** [+0.028, +0.294]; [+0.025, +0.305] | +0.032 | **+0.241** |
| `epm_v2 − pipm_classic` | **−0.339** | **−0.328** | **−0.348** | **−0.322** |
| `bpm_bpm2 − team_daily` | **−0.111** [−0.187, −0.034]; [−0.187, −0.037] | −0.045 | **−0.192** | **−0.312** |
| `pipm_classic − team_daily` | **+0.268** | **+0.446** | **+0.188** | +0.251 (week interval spans 0) |
| `darko_dpm − team_daily` | −0.030 | **+0.185** | **−0.197** | −0.094 |
| `ei_daily − team_daily` | −0.005 | **+0.209** | −0.086 | +0.035 |

**Reading.**
- **The game ranking differs from the possession ranking.** `bpm_bpm2` has the best Gold projected RMSE and log loss, and `openrapm` leads Silver. `bpm_bpm2` is the only model whose projected-minutes margin RMSE beats `team_daily` with both intervals excluding 0 (Gold, −0.111). In Silver projected, no model beats `team_daily` with intervals excluding 0, and `ei_daily`, `darko_dpm` and `pipm_classic` are significantly worse.
- **BPM's possession-versus-game split** (Gold: worst matched model, but best projected games) repeats the #338 finding.
- **`epm_v2` over `ei_daily`** shows on every regular-season game view in both cohorts, with intervals excluding 0. In Gold playoffs it is inconclusive.
- **PIPM** is the weakest player model on regular-season games in every view.
- **Calibration.** Projected calibration slopes are above 1 for every arm except `hca`: 1.13–1.38 for player models in Gold and 1.08–1.43 in Silver, with `pipm_classic` highest. So their predictions are under-dispersed and would benefit from a wider spread. Brier and calibration intercepts are in the JSON.

## Offense and defense splits

These use matched MSE with the other component zeroed, under the shared context. Paired intervals against `ei_daily` and `darko_dpm` are in the JSON.

| Arm | Gold offense-only | Gold defense-only | Silver offense-only | Silver defense-only |
| --- | --- | --- | --- | --- |
| `epm_v2` | 14,271.10 | **14,284.47** | **14,300.49** | 14,309.20 |
| `ei_daily` | **14,270.51** | 14,286.68 | 14,300.58 | 14,310.24 |
| `darko_dpm` | 14,290.21 | 14,292.64 | 14,317.65 | 14,318.77 |
| `lebron` | 14,294.79 | 14,305.21 | 14,321.25 | 14,328.54 |
| `openrapm` | 14,293.92 | 14,289.44 | 14,316.48 | **14,308.31** |
| `pipm_classic` | 14,296.98 | 14,289.93 | 14,319.68 | 14,314.33 |
| `bpm_bpm2` | 14,311.91 | 14,287.75 | 14,329.79 | 14,312.39 |

EPM's lead is mostly offensive. On defense alone, `openrapm`, `bpm_bpm2` and `pipm_classic` are close to EPM, and `openrapm` is lowest in Silver. The role-only views carry each model's level bias, so the side gaps are not level-free.

## Segments (`context_matched` MSE)

The rookie, low-minute and traded segments follow the protocol definitions. A possession belongs to one of these segments if any player on the court qualifies. `established` is the complement of `rookie`: no rookie on the court. All 36 paired intervals per segment are in the JSON. They are game-clustered only, as are the role-only intervals. Week-clustered intervals cover the full-cohort `context_matched` and `context_calibrated` possession views (`head_to_head` in the JSON) and every game view.

| Arm | Gold established | Gold rookie | Gold low-minute | Gold traded | Silver established | Silver rookie | Silver low-minute | Silver traded |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Possessions | 184,442 | 234,037 | 256,961 | 130,703 | 83,167 | 127,151 | 157,805 | 51,482 |
| `epm_v2` | 14,333.5 | **14,200.0** | **14,290.2** | **14,220.7** | **14,310.1** | **14,265.6** | 14,305.6 | 14,268.5 |
| `ei_daily` | **14,333.0** | 14,201.2 | 14,290.5 | 14,221.6 | 14,311.6 | 14,268.2 | 14,308.1 | 14,273.8 |
| `darko_dpm` | 14,341.9 | 14,208.9 | 14,299.8 | 14,230.9 | 14,320.4 | 14,270.9 | 14,312.8 | 14,272.4 |
| `lebron` | 14,337.9 | 14,204.2 | 14,293.3 | 14,222.8 | 14,316.7 | 14,266.0 | **14,305.6** | **14,262.1** |
| `openrapm` | 14,351.7 | 14,213.6 | 14,302.3 | 14,230.8 | 14,324.0 | 14,273.4 | 14,311.8 | 14,269.8 |
| `pipm_classic` | 14,366.1 | 14,218.3 | 14,308.9 | 14,235.5 | 14,327.9 | 14,280.6 | 14,314.4 | 14,273.6 |
| `bpm_bpm2` | 14,379.1 | 14,225.4 | 14,318.2 | 14,249.5 | 14,337.6 | 14,286.5 | 14,323.1 | 14,283.9 |
| `team_daily` | 14,352.5 | 14,218.7 | 14,308.4 | 14,243.0 | 14,330.9 | 14,286.1 | 14,326.6 | 14,289.9 |
| `hca` | 14,362.5 | 14,239.4 | 14,323.9 | 14,260.6 | 14,343.1 | 14,307.5 | 14,345.2 | 14,314.9 |

An EPM arm is lowest in every segment except two Silver segments, where `lebron` is lowest: traded-player possessions, and low-minute possessions (14,305.56 against `epm_v2`'s 14,305.62, game interval [−4.18, +4.49]). `ei_daily` edges `epm_v2` on Gold established-only possessions. The middle of the order shifts between segments. `bpm_bpm2` is the weakest player model in every segment, and `pipm_classic` is second-weakest everywhere except Silver traded possessions, where it edges `ei_daily`. The traded segment is where the fewest model pairs separate: 16 of 21 model–model intervals exclude 0 in Gold and 10 of 21 in Silver. Home and away offensive possessions are in the JSON and show nearly the same order.

## Playoffs (ratings held at the last regular-season checkpoint)

| Arm | Gold matched MSE | Gold bias² | Gold var_mse | Gold proj. RMSE | Silver matched MSE | Silver bias² | Silver var_mse | Silver proj. RMSE |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `team_daily` | **14,157.76** | 0.08 | 14,157.68 | **16.066** | **14,080.98** | 4.57 | **14,076.41** | **15.816** |
| `hca` | 14,166.97 | 0.08 | 14,166.89 | 16.931 | 14,101.51 | 4.52 | 14,096.99 | 17.431 |
| `ei_daily` | 14,167.51 | 26.71 | 14,140.80 | 16.277 | 14,118.84 | 30.96 | 14,087.88 | 17.091 |
| `lebron` | 14,170.20 | 31.30 | **14,138.89** | 16.594 | 14,131.77 | 48.66 | 14,083.12 | 17.055 |
| `epm_v2` | 14,175.98 | 34.98 | 14,140.99 | 16.317 | 14,111.85 | 29.31 | 14,082.54 | 16.886 |
| `openrapm` | 14,203.69 | 63.42 | 14,140.27 | 16.455 | 14,152.70 | 66.31 | 14,086.39 | 16.830 |
| `darko_dpm` | 14,207.87 | 63.44 | 14,144.42 | 16.591 | 14,150.04 | 64.54 | 14,085.50 | 17.042 |
| `pipm_classic` | 14,231.24 | 88.97 | 14,142.26 | 16.396 | 14,170.99 | 82.58 | 14,088.42 | 16.813 |
| `bpm_bpm2` | 14,250.35 | 106.31 | 14,144.04 | 16.392 | 14,192.52 | 101.69 | 14,090.83 | 16.438 |

- **Possessions.** Starter-heavy playoffs amplify the centering bias (#403): bias² is 27–106 for player models. So `team_daily` wins the matched view in both seasons. In Gold, every player model has lower `var_mse` than `team_daily`, and the models are within 5.6 of each other. The game-clustered interval excludes 0 for `epm_v2` (**−16.69** [−28.95, −4.92]), `ei_daily`, `darko_dpm`, `lebron` and `openrapm`, but not for `pipm_classic` or `bpm_bpm2`. In Silver no player model separates from `team_daily` on `var_mse`, and `team_daily` is lowest.
- **Games.** `team_daily` has the best projected margin RMSE in both seasons.
- **Small samples.** There are 165 and 84 playoff possession games (166 and 85 team games), and the week clusters number about 8 per season. Treat the playoff week intervals as unreliable.

## Coverage

These are missing-slot counts, which mean zero centered impact in the matched views, and cold-minute shares, which are the game fallback.

| Arm | Gold missing O / D slots | Gold possessions with fallback | Gold actual cold-minute share | Silver missing O / D | Silver actual cold share |
| --- | --- | --- | --- | --- | --- |
| `epm_v2` | 3,008 / 2,978 | 4,881 | 0.14% | 2,092 / 2,078 | 0.20% |
| `ei_daily` | 3,274 / 3,241 | 5,308 | 0.15% | 2,187 / 2,169 | 0.21% |
| `darko_dpm`, `lebron` | 2,955 / 2,927 | 4,777 | 0.14% | 2,092 / 2,078 | 0.20% |
| `openrapm` | 3,614 / 3,588 | 5,856 | 0.17% | 2,447 / 2,438 | 0.23% |
| `pipm_classic`, `bpm_bpm2` | 3,634 / 3,608 | 5,883 | 0.17% | 2,447 / 2,438 | 0.23% |

- **Rookies.** Nearly all missing slots are rookies. Gold has 2,955 missing rookie offense slots for every arm except `openrapm` (2,957), and Silver has 2,092 for every arm.
- **Projected minutes.** The projected-minutes cold share is 0 in Silver for every arm. In Gold it is 3.1e-6 for `pipm_classic` and `bpm_bpm2`, 1.2e-7 for `openrapm` and 0 for the others: almost every projected rotation player has a rating.
- **Game replacement value.** The choice for PIPM and BPM (−2.0 versus the 0 used in #332/#338) therefore matters mainly in the actual-minutes views and is negligible in the projected views. A Gemini review the maintainer shared reported the effect as about 0.007–0.010 actual-minutes and ≤ 0.00002 projected-minutes margin RMSE (recorded in the freeze manifest). BIL did not reproduce those figures.

## Native diagnostic (regular season)

| Arm | Gold native MSE | native − matched | Silver native MSE | native − matched |
| --- | --- | --- | --- | --- |
| `epm_v2` | 14,256.00 | −2.86 | 14,283.54 | +0.32 |
| `darko_dpm` | 14,256.19 | −11.31 | 14,283.76 | −6.73 |
| `ei_daily` | 14,257.77 | −1.52 | 14,285.90 | +0.55 |
| `openrapm` | 14,291.99 | +17.53 | 14,318.92 | +25.50 |
| `lebron` | 14,292.81 | +29.68 | 14,320.33 | +34.26 |

`pipm_classic` and `bpm_bpm2` have no native head in M11. Their native views, which borrow LEBRON's level, are in #332 and #338.

## Player diagnostics

**Next-season RAPM.** The comparison takes each model's last regular-season pregame snapshot against the following season's independent single-season zero-prior RAPM, using one common intersection (players with at least 250 possessions per role). The table gives Pearson r (offense / defense / total) and total RMSE.

| Arm | 2023 → 2024 (414 players) | Total RMSE | 2024 → 2025 (415 players) | Total RMSE |
| --- | --- | --- | --- | --- |
| `epm_v2` | 0.441 / 0.354 / 0.438 | 1.83 | 0.444 / 0.380 / 0.436 | 1.89 |
| `ei_daily` | 0.428 / 0.335 / 0.423 | **1.67** | 0.430 / 0.361 / 0.422 | **1.75** |
| `darko_dpm` | 0.480 / 0.361 / 0.445 | 1.98 | 0.445 / 0.372 / 0.422 | 2.08 |
| `lebron` | 0.446 / 0.350 / 0.411 | 2.70 | 0.459 / 0.329 / 0.446 | 2.53 |
| `openrapm` | 0.467 / 0.360 / 0.416 | 2.47 | 0.446 / 0.335 / 0.405 | 2.42 |
| `pipm_classic` | **0.508 / 0.397 / 0.461** | 2.42 | **0.465 / 0.400 / 0.466** | 2.33 |
| `bpm_bpm2` | 0.477 / 0.333 / 0.396 | 2.79 | 0.431 / 0.323 / 0.374 | 2.75 |

`pipm_classic` has the highest next-season correlation in both years, although it is the weakest player model on regular-season games and among the weakest on possessions. The EPM arms have the lowest RMSE, which reflects their shrunken scale. No intervals are computed for these diagnostics.

**Year-to-year total r.** Each arm uses its own intersection of consecutive end-of-season snapshots (the `players` counts differ), so these are not comparable across arms. In 2023→24 and 2024→25 respectively:

| Arm | 2023→24 r | 2024→25 r |
| --- | --- | --- |
| `epm_v2` | 0.791 | 0.690 |
| `ei_daily` | 0.818 | 0.768 |
| `darko_dpm` | 0.927 | 0.911 |
| `lebron` | 0.889 | 0.881 |
| `openrapm` | 0.718 | 0.676 |
| `pipm_classic` | 0.835 | 0.816 |
| `bpm_bpm2` | 0.820 | 0.811 |

Pairwise same-date O/D/total agreement between all models is in `player_diagnostics.<season>.agreement`.

## Provenance and gaps matrix

| Arm | Exact replication? | Clock | Native head in M11 | Cold / replacement | Known gaps |
| --- | --- | --- | --- | --- | --- |
| `epm_v2` | Architectural replication from published methodology. No claim of exact EPM fidelity (rule 8); uses no EPM outputs (rules 1–2) | Daily pregame origins 2021–26 | Yes (residual level, context, cold pair) | #218 proxy | Gold and Silver were seen during #438. The §9 published-EPM agreement is descriptive only. |
| `ei_daily` | BIL incumbent | M9.6 daily replay | Yes | M9.6 cold pair | Not bit-identical to #129 arrays (MSE gap 0.003; `epm-validation-v2.md`) |
| `darko_dpm` | Internal DPM reconstruction (M9.6 v2) | M9.6 daily replay | Yes | M9.6 cold pair | Cup-date carry for 2024-12-14 and 2025-12-13 |
| `lebron` | LEBRON v2 `classic_A` | Lag-1 rater | Yes | −2.7 | Same-day native release parity is separate; `lebron-2026` is not in the cache |
| `openrapm` | OpenRAPM v3 | Daily as-of fit | Yes (level only) | 0 | No context head |
| `pipm_classic` | PIPM classic constants (2018) | As-of cutoffs plus prior-season carry | No | −2.0 | Freeze historical for the harness only (ADR-0058). 2024-12-09 reuses the previous cutoff. Carry universe inflates the centering bias. |
| `bpm_bpm2` | BPM 2.0 | As-of cutoffs | No | −2.0 | Inactive carry rows inflate the centering bias (#403). Possession and game rankings diverge. |
| `team_daily`, `hca` | Baselines | Daily team ridge / none | — | — | — |

**Limitations.**
- No untouched cohort. Both regular-season cohorts and their playoffs were inspected before this freeze.
- The primary matched view carries per-model level bias (ADR-0058). Read `var_mse` and the level-invariant game heads beside it.
- Week-clustered intervals have about 25 clusters per regular season and about 8 per playoff season.
- Next-season RAPM and year-to-year diagnostics have no intervals. Year-to-year intersections differ by arm.
- The rookie and low-minute segments overlap heavily, and each covers over half of all possessions.

## Reproduce

From the repository root at commit `c4c5ec0` (or a clean worktree of it), with the pilot and RAPM extras installed and the private data under `data/`:

```sh
python -m bil.evaluation.m11_v1 shared --data data --benchmark /tmp/m11-v1/m11
python -m bil.evaluation.m11_v1 supplement --data data --benchmark /tmp/m11-v1/m11 \
  --supplement /tmp/m11-v1/supplement.json
python -m bil.evaluation.m11_v1 report --benchmark /tmp/m11-v1/m11 \
  --supplement /tmp/m11-v1/supplement.json --output /tmp/m11-v1/m11-v1-benchmark.json
```

`shared` refuses to run unless the freeze manifest is committed. It also refuses if `src`, the protocol or the context freeze changed since the pinned code commit, or if any freeze, config hash or artifact digest differs from the manifest. Phase 3 models should be scored on these keys and views, compared against the frozen `m11-v1-benchmark.json`, and registered before scoring (#349).
