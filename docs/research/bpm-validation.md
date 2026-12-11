# BPM 2.0 chronological validation (#338)

This is the preregistered validation of [spec §7](bpm-methodology.md#7-preregistered-evaluation-for-338), run on the M11 harness. The ratings are [bpm-rating-v3](bpm-rating.md). The freeze record is [bpm-freeze-v1.json](bpm-freeze-v1.json), merged at `ac28c26` (#409) before any 2023+ outcome was scored. The run used that commit's source tree and freeze hash `39c5aecc…e408`. The machine-readable results are in [bpm-validation-v1.json](bpm-validation-v1.json), built by `bil.models.bpm.report` from the private run outputs. `bpm-rating-v4` was rescored under `bpm-freeze-v2`; see the [v2 rescore](#v2-rescore-on-bpm-rating-v4-414).

**Evidence class.** Every result is **Experimental**:
- Gold 2023–25 was previously inspected, and Silver 2025–26 is development-exposed (ADR-0051).
- `bpm2` uses S8's published 2020 coefficients, fit on 1996–97 to 2015–16 RAPM. The `pts-fit` team-context baseline B was fit on 2003–04 to 2015–16 team logs. The pre-2023 development folds overlap those windows, and there is zero overlap with 2023–26. This run scored only Gold and Silver and the 2021–22 calibration games for the margin heads, so no pre-2023 fold is a headline result here.
- Nothing was selected on any fold. `bpm2` has no fitted parameter, and every variant was fixed in the spec before scoring.
- No published BPM, EPM or other output was used. Published BPM is an agreement diagnostic only, used after the freeze ([#339 audit](#published-bpm-agreement-audit-339)).

## Design

| Item | Value |
| --- | --- |
| Arms | The 9 arms in [bpm-rating.md](bpm-rating.md): `bpm2` (reference), `t_off`, `t_raw`, `lead_off`, `t_pad`, `pos3`, `pts_season`, `pts_off`, `carry_none`. `pipm_classic` is the structural comparator. |
| Snapshot for a date | As-of rows at the latest cutoff on or before the date, using games strictly before that cutoff, plus the prior-season carry (spec §3.8). Opening day is carry only. |
| Native predictor (primary) | level + ΣO − ΣD, per 100 possessions, with ΣO and ΣD the OBPM and DBPM sums. The level is M11's lag-1 LEBRON v2 `classic_A` `recent:30` head, reused without reselection. Players with no rating get the replacement split (−1.7, −0.3). There is no context or home-court term, so native `bpm2`, `pipm_classic` and `lebron` differ only in player ratings. |
| Shared M11 views (secondary) | `bil.evaluation.m11_run.run` on canonical exports. Possessions are scored as the shared context head plus mean-centered signals. Game metrics use matched daily margin heads fit on the calibration seasons in the freeze record, with minutes and pace fixed. |
| Scored | DARKO's exact possessions and games. Gold: 418,479 possessions in 2,423 games (36,367 in 210 games in days 0–14). Silver: 210,318 in 1,221 games (18,708 in 108 games in days 0–14). Unrated player-slots: 7,242 (Gold) and 4,885 (Silver) in the native view. |
| Decision rule | An arm improves only if the game-clustered 95% interval (2,000 resamples, seed 2023) of the paired possession-MSE difference lies entirely below 0. |
| Run | Native: 19 s, 1.7 GB peak. Shared: 74 s, 2.1 GB peak (from the run manifests). |

## Primary result: native view

Possession MSE, where lower is better. Gold 2023–25 (previously inspected):

| Model | All | Days 0–14 | After day 14 |
| --- | --- | --- | --- |
| `darko_dpm` (native head includes context) | 14,256.19 | 14,165.26 | 14,264.84 |
| `ei_daily` (native head includes context) | 14,257.77 | 14,170.93 | 14,266.03 |
| `lebron` (lag-1) | 14,292.81 | 14,213.49 | 14,300.36 |
| **`bpm2`** | **14,296.61** | **14,211.48** | **14,304.71** |
| `pipm_classic` | 14,298.88 | 14,277.74 | 14,300.89 |

Paired differences, `bpm2` − comparator, with game-clustered 95% intervals. Negative means `bpm2` predicts better. Bold marks an interval that excludes 0.

| Pair | All | Days 0–14 | After day 14 |
| --- | --- | --- | --- |
| `bpm2` − `lebron` | **+3.80 [+0.71, +6.75]** worse | −2.01 [−15.22, +11.18] | **+4.36 [+1.31, +7.35]** worse |
| `bpm2` − `lebron_native` (same-day) | **+3.23 [+0.07, +6.25]** worse | −12.81 [−27.65, +0.79] | **+4.76 [+1.72, +7.79]** worse |
| `bpm2` − `pipm_classic` (structural) | −2.27 [−5.47, +0.87] | **−66.26 [−89.31, −43.98]** better | **+3.82 [+1.38, +6.25]** worse |
| `bpm2` − `darko_dpm` | +40.42 (no interval) | +46.21 (no interval) | +39.87 (no interval) |
| `bpm2` − `ei_daily` | +38.85 (no interval) | +40.55 (no interval) | +38.68 (no interval) |

DARKO and EI native heads include a fitted context term, so their native MSE is shown without a verdict (as in #332). Their verdicts come from the shared views below. The native view has no `team_daily` or `hca`; those comparisons are also in the shared views.

Silver 2025–26 (development-exposed):

| Model | All | Days 0–14 | After day 14 |
| --- | --- | --- | --- |
| `darko_dpm` (native head includes context) | 14,283.76 | 14,304.54 | 14,281.73 |
| `ei_daily` (native head includes context) | 14,285.90 | 14,306.04 | 14,283.94 |
| `lebron` (lag-1) | 14,320.33 | 14,348.72 | 14,317.56 |
| **`bpm2`** | **14,328.77** | **14,338.24** | **14,327.84** |
| `pipm_classic` | 14,329.08 | 14,402.00 | 14,321.96 |

| Pair | All | Days 0–14 | After day 14 |
| --- | --- | --- | --- |
| `bpm2` − `lebron` | **+8.43 [+3.91, +13.28]** worse | −10.48 [−28.86, +7.09] | **+10.28 [+5.88, +14.71]** worse |
| `bpm2` − `lebron_native` | **+8.85 [+4.41, +13.51]** worse | −1.75 [−20.68, +17.59] | **+9.88 [+5.52, +14.32]** worse |
| `bpm2` − `pipm_classic` | −0.32 [−4.90, +4.42] | **−63.77 [−95.80, −33.56]** better | **+5.88 [+2.28, +9.47]** worse |
| `bpm2` − `darko_dpm` | +45.00 (no interval) | +33.70 (no interval) | +46.11 (no interval) |
| `bpm2` − `ei_daily` | +42.86 (no interval) | +32.19 (no interval) | +43.90 (no interval) |

**Reading.**
- `bpm2` is worse than LEBRON v2 on the registered primary metric in both cohorts overall, and after day 14. It is inconclusive against LEBRON in days 0–14 in both cohorts.
- By Gold season, `bpm2` − `lebron` is **+5.77 [+1.60, +9.65]** in 2023 and +1.82 [−2.35, +6.38] in 2024.
- `bpm2` is the only arm paired with `lebron` natively, and its interval is never entirely below 0, so it does not improve on LEBRON in the preregistered sense. Other arms were not paired with `lebron` (gap below). Their point MSE in days 0–14 is lower than `lebron`'s: Gold `t_pad` (−4.45), `lead_off` (−2.75), `pos3` (−0.83), `pts_season` (−0.23); Silver `t_pad` (−15.33) and others. No interval was computed for those, so none is a result.
- Per the freeze record, Gold, all regular-season possessions and days 0–14 are the primary result. Silver and after day 14 are secondary.
- The pure box-score floor sits about 40 possession-MSE points above DARKO and EI on the native view. Those native heads carry a context term, so this gap is descriptive.

## Ablations against `bpm2` (native view)

**Sign convention.** Each value is ablation − `bpm2`, in possession MSE. A positive value means `bpm2`'s choice beats the alternative. A negative value is a negative ablation for `bpm2`: the alternative predicts better. The structural row is the exception: it is `bpm2` − `pipm_classic`, so a negative value favors `bpm2`. Bold marks a game-clustered 95% interval that excludes 0.

| Ablation | Gold, all | Gold, days 0–14 | Silver, all |
| --- | --- | --- | --- |
| `T-off` (raw BPM, no team adjustment) | **+144.58 [+135.41, +154.53]** | **+146.02 [+114.43, +175.63]** | **+124.71 [+111.76, +137.58]** |
| `T-raw` (unshrunk team target, no schedule adjustment) | **+0.77 [+0.07, +1.50]** | **+4.82 [+0.53, +9.61]** | +0.77 [−0.05, +1.56] |
| `lead-off` | **−0.38 [−0.62, −0.12]** | **−0.74 [−1.45, −0.02]** | −0.22 [−0.58, +0.14] |
| `T-pad` | **−1.27 [−2.05, −0.41]** | −2.44 [−6.38, +1.62] | **−1.26 [−2.32, −0.15]** |
| `pos3` (position and role fixed at 3) | +0.46 [−0.69, +1.58] | +1.19 [−2.33, +4.80] | −0.75 [−2.53, +1.02] |
| `pts-season` | **+1.75 [+1.37, +2.13]** | **+1.78 [+0.58, +2.99]** | **+1.73 [+1.14, +2.31]** |
| `pts-off` | **+1.74 [+1.30, +2.18]** | **+2.42 [+0.94, +3.86]** | **+1.81 [+1.15, +2.49]** |
| `carry-none` | **+6.67 [+4.47, +9.04]** | **+66.97 [+44.86, +92.49]** | **+6.97 [+4.23, +9.99]** |
| Structural: `bpm2` − `pipm_classic` | −2.27 [−5.47, +0.87] | **−66.26 [−89.31, −43.98]** | −0.32 [−4.90, +4.42] |

Other slices:
- After day 14, Gold: `carry-none` **+0.93 [+0.07, +1.80]**, `lead-off` **−0.34 [−0.62, −0.07]**, `T-pad` **−1.16 [−1.98, −0.33]**, `T-raw` +0.39 [−0.22, +1.05], `pos3` +0.39 [−0.84, +1.54].
- Silver days 0–14: `carry-none` **+72.29 [+46.48, +99.66]**, `T-off` **+125.60 [+88.68, +163.76]**. Every other ablation is inconclusive there.
- By Gold season, `T-off` is **+149.55** in 2023 and **+139.56** in 2024.
- Clocks (descriptive against as-of) are scored for stability only; see Stability.

**Negative ablations, reported directly.**
- `lead-off` beats `bpm2` in Gold overall (−0.38) and days 0–14. This confirms the spec's concern that the sign of the lead correction is uncertain (unknown 4). The effect is tiny and inconclusive in Silver.
- `T-pad` beats `bpm2` in Gold overall and in Silver overall (about −1.3 each), and is inconclusive in the early window.
- `pos3` (no position or role interpolation) is inconclusive everywhere in the native view, so the interpolation is not shown to help.
- `bpm2` stays the documented reference (project plan rule 3). No arm was adopted or tuned.

## Falsification (spec §7)

- **Does as-of `bpm2` beat `hca` and `team_daily` on possession MSE? Not established under the frozen M11 view. The falsification condition is met in both cohorts.** These pairs exist only in the shared M11 views (context-matched possessions), which are strongly affected by the #403 unweighted snapshot centering bias (see the post-review addendum below):
  - Gold: against `team_daily` **+15.47 [+8.25, +22.59]** (worse); against `hca` −0.54 [−8.51, +7.43] (inconclusive).
  - Silver: against `team_daily` +2.84 [−6.03, +11.97] (inconclusive); against `hca` **−14.90 [−25.09, −4.46]** (better).
  - Playoffs, held at the last regular-season day: `bpm2` is worse than both `team_daily` and `hca` in Gold (**+92.58**, **+83.38**) and Silver (**+111.54**, **+91.01**).
  - Margin RMSE and log loss are more favorable than possessions. See the shared-views section.
- **Does the team adjustment hurt? No, in the registered pair.** `T-off` − `bpm2` is **+144.58 [+135.41, +154.53]** in Gold, and it is worse in every slice, season and cohort scored. In the shared views `T-off` is also worse than `bpm2` (14,328.84 against 14,293.11 in Gold, margin RMSE 14.605 against 13.980).
  - Caveat, **Inferred**, partly tested: raw BPM is an intercept-free sum whose league mean sits near +8 to +11 (bpm-rating.md), and `t_off` mixes scales for low-minute players (known deviation). Level and scale plausibly explain most of the +145 native gap.
  - They do not explain all of it. `t_off` is still worse in the mean-centered shared possession view (14,328.84 against 14,293.11), under game heads that remove level and scale (margin RMSE 14.605 against 13.980), and on scale-invariant next-season RAPM r (0.299 against 0.396 for 2023 to 2024). So the team adjustment helps beyond level and scale. How much it helps is not isolated.
  - #332 saw a different pattern for a re-centered `T-off`. No re-centered `T-off` was preregistered here, so none was scored.
  - Among the team-adjustment variants, `T-raw` is slightly worse than `bpm2` and `T-pad` slightly better, as listed above.
- **Raw-BPM drift triggered.** The minute-weighted league mean of raw BPM ranges from 8.35 to 10.71 across 2003–04 to 2025–26, a range of **2.37 points per 100**, above the 1-point threshold (`bpm-rating-v3.json`). It is reported, not fixed. `pts-season`, the registered answer in the grid, is worse than `bpm2` (+1.75 [+1.37, +2.13]), so it does not help.
- **Every negative ablation** is listed in the ablations section: `lead-off` and `T-pad` beat `bpm2`, `pos3` is inconclusive, and the structural pair is mixed (see below).
- **Inconclusive results** are marked as such throughout. This includes `bpm2` against `hca` (Gold), `team_daily` (Silver) and `lebron` in days 0–14.

## Structural head-to-head: `bpm2` against `pipm_classic`

`pipm_classic` adds the plus-minus step and the `T-raw` team rule on top of the box-score core, so this pair isolates what that step adds beyond BPM 2.0's structure. Values are `bpm2` − `pipm_classic`; negative favors `bpm2`.
- Overall, the result is inconclusive in both cohorts (Gold −2.27 [−5.47, +0.87], Silver −0.32 [−4.90, +4.42]).
- `bpm2` is better in days 0–14: Gold **−66.26 [−89.31, −43.98]**, Silver **−63.77 [−95.80, −33.56]**. #332 found that `T-raw` imposes unshrunk team ratings early, costing about +64 against LEBRON in that window.
- After day 14, `pipm_classic` is better: Gold **+3.82 [+1.38, +6.25]** and Silver **+5.88 [+2.28, +9.47]**. The plus-minus step helps in the established part of the season.
- In the shared views, `pipm_classic` has lower possession MSE than `bpm2` (14,283.42 against 14,293.11 in Gold), but worse margin RMSE (14.360 against 13.980) and log loss (0.6244 against 0.6045). The shared harness has no paired `pipm_classic`–`bpm2` entry.

**Secondary additions beyond §7:** `bpm2` against `lebron` (lag-1) and `lebron_native` (same-day). Both are labeled in the freeze record as secondary, with the same decision rule. Results are in the primary tables above. The `lebron_native` diagnostic gives the same conclusions as the leak-safe `lebron`.

## Shared M11 views (secondary)

Possession MSE is context-matched. Game metrics are projected-minutes heads. Lower is better. Both views use the harness's matched daily margin heads. The cold prior in the shared view is 0, meaning a neutral deviation from the snapshot mean, not the replacement split (known deviation below).

| Model | Gold possession MSE | Gold margin RMSE | Gold log loss | Silver possession MSE | Silver margin RMSE | Silver log loss |
| --- | --- | --- | --- | --- | --- | --- |
| `ei_daily` | 14,259.29 | 14.086 | 0.6078 | 14,285.35 | 14.753 | 0.6111 |
| `lebron` | 14,263.13 | 14.055 | 0.6086 | 14,286.07 | 14.674 | 0.6032 |
| `darko_dpm` | 14,267.50 | 14.061 | 0.6075 | 14,290.49 | 14.729 | 0.6073 |
| `openrapm` | 14,274.46 | 14.010 | 0.6065 | 14,293.43 | 14.433 | 0.5870 |
| `team_daily` | 14,277.64 | 14.091 | 0.6097 | 14,303.83 | 14.544 | 0.5948 |
| `pos3` | 14,280.29 | 13.983 | 0.6048 | 14,297.71 | 14.522 | 0.5951 |
| `pipm_classic` | 14,283.42 | 14.360 | 0.6244 | 14,299.29 | 14.990 | 0.6160 |
| `t_pad` | 14,291.96 | 14.003 | 0.6053 | 14,305.37 | 14.521 | 0.5969 |
| **`bpm2`** | **14,293.11** | **13.980** | **0.6045** | **14,306.67** | **14.499** | **0.5937** |
| `hca` | 14,293.65 | 15.735 | 0.6897 | 14,321.57 | 16.430 | 0.6873 |
| `t_off` | 14,328.84 | 14.605 | 0.6355 | 14,330.98 | 15.023 | 0.6218 |

`pos3`, `T-pad` and the other arms are descriptive here: the harness pairs each model only with `team_daily`, `darko_dpm`, `ei_daily` and `hca`. Among the `bpm2` ablations, `pos3` has the lowest shared possession MSE in both cohorts. This is unregistered, and its native pair is inconclusive.

**Paired `bpm2` differences, shared views** (`bpm2` − reference; negative favors `bpm2`; game-clustered intervals, with week-clustered RMSE intervals noted):

| Comparison | Gold | Silver |
| --- | --- | --- |
| Possession MSE vs `team_daily` | **+15.47 [+8.25, +22.59]** | +2.84 [−6.03, +11.97] |
| Possession MSE vs `hca` | −0.54 [−8.51, +7.43] | **−14.90 [−25.09, −4.46]** |
| Possession MSE vs `darko_dpm` | **+25.61 [+21.93, +29.05]** | **+16.18 [+11.42, +21.33]** |
| Possession MSE vs `ei_daily` | **+33.82 [+29.07, +38.47]** | **+21.32 [+15.25, +27.62]** |
| Projected margin RMSE vs `team_daily` | **−0.111 [−0.187, −0.034]** (week **[−0.187, −0.037]**) | −0.045 [−0.162, +0.073] |
| Projected margin RMSE vs `hca` | **−1.754 [−1.995, −1.521]** | **−1.931 [−2.279, −1.583]** |
| Projected margin RMSE vs `darko_dpm` | −0.081 [−0.172, +0.016] | **−0.229 [−0.370, −0.091]** (week **[−0.374, −0.082]**) |
| Projected margin RMSE vs `ei_daily` | **−0.106 [−0.200, −0.006]** (week [−0.220, +0.008], inconclusive) | **−0.253 [−0.398, −0.104]** |
| Projected log loss vs `team_daily` | **−0.0052 [−0.0094, −0.0009]** | −0.0011 [−0.0077, +0.0057] |
| Projected log loss vs `darko_dpm` | −0.0029 [−0.0086, +0.0029] | **−0.0136 [−0.0216, −0.0057]** |
| Projected log loss vs `ei_daily` | −0.0032 [−0.0088, +0.0026] | **−0.0174 [−0.0262, −0.0088]** |
| Actual-minutes margin RMSE vs `team_daily` | **−0.182 [−0.311, −0.051]** | **−0.305 [−0.494, −0.114]** |
| Actual-minutes margin RMSE vs `darko_dpm` | +0.015 [−0.087, +0.124] | **−0.211 [−0.353, −0.074]** |

Reading:
- On possessions, `bpm2` loses to DARKO and EI in both cohorts and to `team_daily` in Gold. Possession MSE is the primary metric.
- On game margin and log loss, `bpm2` has the lowest Gold values in the table above and, in Silver, the lowest among the displayed models except `openrapm` (14.433, 0.5870). `t_raw` is also lower in Silver margin RMSE (14.491 against 14.499, not in the table). It beats `hca` in every projected and actual slice and `team_daily` in most Gold slices. Against DARKO it is inconclusive in Gold (projected) and better in Silver. Against EI it is better on Gold projected RMSE only (log loss inconclusive) and better in Silver.
- **Probable cause of the possession-versus-game split.** Two effects operate together in the frozen shared possession view (`m11_run.py`, `m11_ratings.py`):
  1. **Unweighted snapshot centering bias (#403, measured in the post-review addendum below):** subtracting each role's unweighted snapshot mean (`mean(O) − mean(D) = −1.472` for `bpm2` in 2023–24, amplified by retaining inactive zero-minute prior-season carry players with asymmetric O/D replacement shrinkage) injects a `+5.347` pts/100 constant bias (`bias² = 28.59`) in Gold regular season, `+3.761` (`14.14`) in Silver regular season, and `+10.310` / `+10.084` (`106.31` / `101.69`) in Gold/Silver playoffs. This accounts for the bulk of `bpm2`'s apparent loss to `team_daily` and `hca`, its playoff deficit, and `12.02` of `pos3`'s `12.82` apparent Gold shared-view lead over `bpm2`.
  2. **Over-dispersion at unit slope (Inferred, untested):** the game heads fit `a + b·raw` per model (`m11.py`), with projected-head slopes `b` in `shared/manifest.json` of `bpm2` 0.722, `pos3` 0.712 and `pipm_classic` 0.524, against `lebron` 0.926, `darko_dpm` 0.869, `ei_daily` 0.962, `openrapm` 1.087 and `team_daily` 0.982. Even on `var_mse` (removing `bias²`), `bpm2` remains about 6.5–8.8 MSE behind `ei_daily` and `darko_dpm` in Gold. No rescaled possession score was run, because that would be a new analysis.
- **Calibration.** Projected-view calibration slopes and intercepts on logit win probability (Gold, Silver): `bpm2` 1.19 / −0.07 and 1.27 / −0.04, `lebron` 1.13 / −0.07 and 1.16 / −0.03, `darko_dpm` 1.28 / −0.10 and 1.34 / −0.07, `team_daily` 1.16 / −0.08 and 1.26 / −0.05, `pipm_classic` 1.38 / −0.13 and 1.43 / −0.10, `hca` 0.04 / 0.17 and 0.05 / 0.21. Slopes above 1 suggest the margin-head probabilities are somewhat under-dispersed. `t_off` is 1.30 / −0.10 and 1.57 / −0.11. The decile bins are in `benchmark.json` and the JSON, not tabulated here.
- **Playoffs, held at the last regular-season day** (unregistered cohorts in the harness). `bpm2` possession MSE is worse than `team_daily`, `hca`, EI, LEBRON, OpenRAPM and DARKO, with `pipm_classic` closer to them: 14,250.35 against `team_daily` 14,157.76 in Gold, 14,192.52 against 14,080.98 in Silver. Game intervals against `team_daily` are inconclusive in both (game-clustered projected RMSE, Gold +0.326 [−0.089, +0.725], Silver +0.622 [−0.057, +1.326]). The week-clustered intervals against `team_daily` exclude 0 and say worse: Gold [+0.054, +0.574], Silver [+0.055, +1.306]. The two clusterings disagree, so the playoff game result against `team_daily` is not settled. Against `hca`, Gold projected is inconclusive and the Silver projected interval is **−0.993 [−1.847, −0.081]**.

## Stability and next-season RAPM (secondary)

**Next-season independent RAPM**, Pearson r of total ratings (M11 end-of-season snapshots):

| Model | 2023 → 2024 | 2024 → 2025 |
| --- | --- | --- |
| `pipm_classic` | 0.461 | 0.466 |
| `darko_dpm` | 0.445 | 0.422 |
| `lebron` | 0.411 | 0.446 |
| `ei_daily` | 0.423 | 0.422 |
| `openrapm` | 0.416 | 0.405 |
| `bpm2` | 0.396 | 0.374 |
| `t_raw` | 0.397 | 0.377 |
| `t_pad` | 0.391 | 0.370 |
| `lead_off` | 0.391 | 0.368 |
| `carry_none` | 0.380 | 0.380 |
| `pts_off` | 0.379 | 0.369 |
| `pts_season` | 0.378 | 0.368 |
| `pos3` | 0.368 | 0.360 |
| `t_off` | 0.299 | 0.280 |

- `bpm2` correlates with next-season RAPM less than every non-BPM comparator in both years.
- The team adjustment helps this target: `t_off` is far lower (0.299 and 0.280).
- These are point estimates without intervals.

**Year-to-year stability** of total BPM, players with at least 500 MP in both seasons (columns labeled by the later season N+1). The as-of clock uses the final cutoff of each season, and the descriptive (season) clock uses the full season. Correlations are Pearson r. The mean covers 19 pairs ending 2004–2022.

| Arm and clock | Mean, pairs ending 2004–22 | 2023 | 2024 | 2025 |
| --- | --- | --- | --- | --- |
| `bpm2`, season clock | 0.760 | 0.816 | 0.788 | 0.761 |
| `bpm2`, as-of final | 0.759 | 0.816 | 0.786 | 0.762 |
| `t_off`, season clock | 0.750 | 0.801 | 0.789 | 0.746 |
| `t_off`, as-of final | 0.748 | 0.800 | 0.787 | 0.746 |

- Descriptive and as-of clocks agree to within 0.003 for `bpm2`, so the as-of clock loses almost nothing at season end. The clock ablation is for stability only, as registered.
- The team adjustment raises stability slightly (+0.010 in the mean). There are no intervals, so the sizes of these differences are unqualified.
- Stability measures persistence, not accuracy (project plan rule 5).

## Known deviations from the freeze record

- **Shared views use a zero cold prior.** The shared game views load canonical exports, whose cold prior is 0, not the replacement split (−1.7, −0.3) used in the native view. Rookie-heavy games are scored with a neutral BPM there. Unrated slots are rare: the native cold-slot counts are 7,242 (Gold) and 4,885 (Silver).
- **`t_off` mixes scales.** `t_off` as-of values mix scales for low-minute players (bpm-rating.md item 12), so its results, especially the +145 native gap, should not be read as a clean measure of the team constraint.
- **`carry_none` has two cold values.** Zero-minute prior-season players get a total −4.75 (O −4.0375, D −0.7125), while players with no row get the replacement split (−2.0 total). Early-season `carry_none` results (+66.97 in Gold days 0–14, +72.29 in Silver) must be read with that in mind: they are an upper bound on the carry's value, not a clean carry-versus-replacement contrast.

## Gaps report

| Gap | Effect | Status |
| --- | --- | --- |
| Unknown 1: the team-context baseline B and form of the points adjustment | `pts-fit` is the reference. `pts-season` and `pts-off` are both worse by about +1.75 in Gold ([+1.37, +2.13] and [+1.30, +2.18]). | Tested (Original ablations). Not tuned. |
| Unknown 2: the OBPM AST coefficient at position 5 | One value is read as constant. Cannot be ablated without a number. | Not ablatable. #339 audit: no position-5 OBPM residual (mean −0.05 for position ≥ 3.5), so the constant reading is not contradicted (**Inferred**). |
| Unknown 3: schedule adjustment of the team target | `T-raw` is slightly worse (+0.77 Gold). | Tested. |
| Unknown 4: sign of the lead correction | `lead-off` is slightly better (−0.38 Gold, inconclusive Silver). | Tested. `bpm2` keeps the arithmetic. |
| Unknowns 5, 6, 7, 8, 10: OBPM team constant and lead split, minutes versus possession weights, "% of team" scaling, listed-position mapping and role-constant shape, traded players | Not ablated in the spec. | **Not tested.** |
| Unknown 9: small-sample rule in daily ratings | `carry-none` is worse, strongly early (+66.97 Gold days 0–14), but see its two cold values. | Tested with caveat. |
| Unknown 11: restated published BPM history | No published BPM was used. | Not tested here. The #339 table was checked on 2026-12-08 and reflects B-Ref's current values. |
| The pre-2023 development folds | Overlap S8's coefficient window and B's window. Not scored in this run. | Labeled. No headline result uses them. |
| Native level borrowed from LEBRON `recent:30`, no context term | Native BPM and LEBRON are comparable. DARKO and EI native heads are not. | By design (§7). |
| Shared-view cold prior of 0 | Possible small bias in rookie-heavy games | Known deviation. |
| Raw BPM has an intercept-free level near +9 | Drives the `T-off` result. | Inferred. Not scored with a re-centered `T-off`. |
| Possession versus game-metric split in the shared views | `bpm2` loses on possessions and wins on margin and log loss | Measured (#403 addendum below): `bias²` from unweighted snapshot centering adds `28.59` (Gold reg), `14.14` (Silver reg), and `106.31` / `101.69` (Gold/Silver PO), explaining the `team_daily`/`hca` reversal and the `pos3` ranking inversion. Remaining `var_mse` gap to EI/DARKO (~6.5–8.8 Gold) is plausibly over-dispersion (`b = 0.722`, **Inferred**). Tracked in #403. |
| Offensive-only `lbar`, omitted final regular-season day cutoff, and truncated S8 fetch | Biases league-mean `lbar` by −0.50 to −0.64; drops last regular-season game day from playoffs/next-season RAPM/stability; omits 120% team-rating multiplier and leaves `B` unresolved (2016–17 LeBron `+0.51` vs S8) | #414: `bpm-rating-v4` fixes `lbar` and the final-day cutoff. The full S8 text has no 120% multiplier in BPM 2.0, and B remains a registered unknown (see `bpm-methodology.md` §1). Rescored under `bpm-freeze-v2` ([v2 rescore](#v2-rescore-on-bpm-rating-v4-414)), with no verdict changed. The v1 code is reproducible at its freeze commit. |
| Arm-versus-`lebron` native pairs | Only `bpm2` was paired with `lebron`. `t_pad` and others have lower point MSE in days 0–14. | **Not run.** No intervals. |
| Game and possession cohorts differ in size | Game metrics use 2,455 (Gold) and 1,225 (Silver) games, possessions 2,423 and 1,221 | Harness definition. Not reconciled here. |
| `context_free` possession and `actual_established` game views | Computed by the harness | **Not reported** here (in `benchmark.json`, partly in the JSON). |
| Playoff week-clustered intervals | Gold [+0.054, +0.574] and Silver [+0.055, +1.306] for `bpm2` − `team_daily` projected RMSE, against inconclusive game-clustered intervals | Reported in the shared-views section. Clustering disagreement not resolved. |
| Playoffs | The harness holds ratings at the last regular-season day. | Reported descriptively. |
| `bpm2`–`lebron` pairs in the shared views | The harness pairs only with `team_daily`, `darko_dpm`, `ei_daily`, `hca` | **Missing.** Only native `lebron` pairs exist. |
| Native DARKO and EI verdicts | Their heads include context. | **Missing.** Descriptive differences only. |
| Intervals on stability and next-season RAPM | Not produced by the harness. | **Missing.** Point estimates only. |
| Week-clustered intervals on possession MSE | The harness gives week intervals for game metrics only. | **Missing.** Game-clustered only. |
| Per-arm paired possession pairs against `lebron` in the shared views | Not in the harness. | **Missing.** |
| Published BPM agreement | Clean full-season BPM MAE 0.37, corr 0.995 ([#339 audit](#published-bpm-agreement-audit-339)) | Run on v4 after the freeze. The 0.3 falsification fired. Its usage-shaped component sits in the adjusted-points term, probably Unknown 1. With B-Ref box possessions (#433), raw MAE worsens to 0.45, but the usage term explains R² 0.84 and the residual falls to MAE 0.17 (15% of rows > 0.3). No formula defect was found and nothing was tuned. |

## Post-review addendum: #403 unweighted snapshot centering decomposition

**Evidence class:** Unregistered post-review diagnostic on the frozen `data/processed/bpm-validation-v1` exports (no ratings, snapshots, or frozen code were modified; `bpm-freeze-v1.json` remains intact).

Under the frozen M11 protocol (`src/bil/evaluation/m11_ratings.py:79`), `context_matched` possession predictions subtract each side's unweighted snapshot mean (`ratings.mean()`). Because BPM's canonical snapshots retain inactive zero-minute prior-season carry players with asymmetric offense/defense replacement shrinkage (`2023–24` unweighted means: `bpm_bpm2` `mean(O) = −1.612`, `mean(D) = −0.140`, difference `−1.472`; `bpm_pos3` `mean(O) = −1.530`, `mean(D) = −0.320`, difference `−1.210`), unweighted centering injects a large positive level bias into every possession prediction—and an even larger bias in starter-heavy playoffs (#403).

Decomposing `context_matched` MSE into `MSE = bias² + var_mse` (`bias = mean(pred − y)`, `var_mse = Var(pred − y)`):

| Cohort | Model | Reg `cm_mse` | Reg `bias` | Reg `bias²` | Reg `var_mse` | PO `cm_mse` | PO `bias` | PO `bias²` | PO `var_mse` |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Gold 2023–25 | `bpm_bpm2` | 14,293.11 | +5.347 | 28.59 | **14,264.52** | 14,250.35 | +10.310 | 106.31 | **14,144.04** |
| Gold 2023–25 | `bpm_pos3` | 14,280.29 | +4.071 | 16.57 | 14,263.72 | 14,210.46 | +8.228 | 67.71 | 14,142.75 |
| Gold 2023–25 | `bpm_t_pad` | 14,291.96 | +5.334 | 28.45 | 14,263.51 | 14,249.46 | +10.275 | 105.58 | 14,143.88 |
| Gold 2023–25 | `bpm_lead_off` | 14,293.10 | +5.347 | 28.59 | 14,264.51 | 14,249.95 | +10.311 | 106.32 | 14,143.63 |
| Gold 2023–25 | `bpm_t_off` | 14,328.84 | +7.256 | 52.65 | 14,276.18 | 14,302.35 | +12.096 | 146.32 | 14,156.02 |
| Gold 2023–25 | `pipm_classic` | 14,283.42 | +4.234 | 17.92 | 14,265.50 | 14,231.24 | +9.433 | 88.97 | 14,142.26 |
| Gold 2023–25 | `ei_daily` | 14,259.29 | +1.129 | 1.27 | 14,258.02 | 14,167.51 | +5.168 | 26.71 | 14,140.80 |
| Gold 2023–25 | `lebron` | 14,263.13 | +2.058 | 4.24 | 14,258.89 | 14,170.20 | +5.595 | 31.30 | 14,138.89 |
| Gold 2023–25 | `darko_dpm` | 14,267.50 | +3.427 | 11.74 | 14,255.76 | 14,207.87 | +7.965 | 63.44 | 14,144.42 |
| Gold 2023–25 | `hca` | 14,293.65 | −1.771 | 3.14 | 14,290.51 | 14,166.97 | +0.290 | 0.08 | 14,166.89 |
| Silver 2025–26 | `bpm_bpm2` | 14,306.67 | +3.761 | 14.14 | **14,292.53** | 14,192.52 | +10.084 | 101.69 | **14,090.83** |
| Silver 2025–26 | `bpm_pos3` | 14,297.71 | +2.668 | 7.12 | 14,290.59 | 14,151.44 | +8.006 | 64.09 | 14,087.35 |
| Silver 2025–26 | `bpm_t_pad` | 14,305.37 | +3.733 | 13.94 | 14,291.44 | 14,195.88 | +10.209 | 104.23 | 14,091.65 |
| Silver 2025–26 | `bpm_lead_off` | 14,306.86 | +3.761 | 14.15 | 14,292.72 | 14,193.40 | +10.083 | 101.67 | 14,091.74 |
| Silver 2025–26 | `bpm_t_off` | 14,330.98 | +5.017 | 25.17 | 14,305.81 | 14,257.51 | +12.359 | 152.75 | 14,104.76 |
| Silver 2025–26 | `pipm_classic` | 14,299.29 | +2.796 | 7.82 | 14,291.47 | 14,170.99 | +9.087 | 82.58 | 14,088.42 |
| Silver 2025–26 | `ei_daily` | 14,285.35 | +0.617 | 0.38 | 14,284.97 | 14,118.84 | +5.564 | 30.96 | 14,087.88 |
| Silver 2025–26 | `lebron` | 14,286.07 | +1.691 | 2.86 | 14,283.21 | 14,131.77 | +6.975 | 48.66 | 14,083.12 |
| Silver 2025–26 | `darko_dpm` | 14,290.49 | +2.705 | 7.32 | 14,283.17 | 14,150.04 | +8.034 | 64.54 | 14,085.50 |
| Silver 2025–26 | `hca` | 14,321.57 | −1.844 | 3.40 | 14,318.17 | 14,101.51 | +2.127 | 4.52 | 14,096.99 |

Takeaways (diagnostic only; does not alter any registered verdict above):
- **Falsification context:** on `var_mse`, `bpm_bpm2` beats `hca` by `−25.99` (Gold regular), `−22.85` (Gold playoffs), `−25.64` (Silver regular) and `−6.16` (Silver playoffs). It also beats `pipm_classic` in Gold regular (`14,264.52` vs `14,265.50`) and edges `darko_dpm` in Gold playoffs (`14,144.04` vs `14,144.42`). `team_daily` is not decomposed here, so no like-for-like `var_mse` comparison against it is available. *(Corrected at #414: the original wording compared `bpm_bpm2`'s de-biased `var_mse` with `team_daily`'s total MSE.)*
- **Ranking inversion explained:** `12.02` of `bpm_pos3`'s `12.82` Gold shared-view lead over `bpm_bpm2` (`7.02` of `8.96` in Silver) is `bias²` rather than variance (`var_mse` differs by `0.80` in Gold and `1.94` in Silver).
- **Remaining gap:** after removing `bias²`, `bpm_bpm2` still trails `ei_daily`, `lebron`, and `darko_dpm` on `var_mse` by `5.6`–`8.8` (Gold regular) and `7.6`–`9.4` (Silver regular), consistent with BPM's pure box-score floor and unit-slope over-dispersion (`b = 0.722`). Resolution of the centering protocol is tracked in #403 before #348; BPM implementation fixes are tracked in #414.

## Published BPM agreement audit (#339)

This section compares BIL's descriptive `bpm2` (season clock) with published values from [Basketball-Reference.com](https://www.basketball-reference.com/) (Sports Reference LLC), as required by #339.
- **Ratings:** `bpm-rating-v4` (contract `bpm-rating-issue-414-v4`, commit `da8242d`).
- **Audit table:** supplied and checked by the maintainer on 2026-12-08. It has 210 rows covering 17 players and 23 seasons, 2003–04 to 2025–26:
  - 174 single-team seasons;
  - 12 multi-team totals;
  - 24 multi-team stints.
- **Where things are kept:** the table stays private under `data/raw/external/`. The repo holds only the aggregates in [bpm-manual-audit-v1.json](bpm-manual-audit-v1.json), from `scripts/bpm_manual_audit.py`.
- **Policy:**
  - No agent fetched Basketball-Reference.
  - The published values are an agreement diagnostic only. No parameter, arm or constant was fitted, chosen or changed against them, and `bpm-freeze-v2` must not use them (spec §6).

**Evidence class:** the agreement numbers are Experimental, and the attributions are Inferred.

### Agreement

Minutes agree closely: mean |ΔMP| 0.4 and maximum 9 across all 210 rows. "Clean" means a single-team season with at least 1,000 minutes and minutes within 1% + 5; 164 rows qualify. Differences are BIL − B-Ref, in points per 100 (VORP in its own units).

| Stratum | n | BPM MAE / max / corr | OBPM MAE / max / corr | DBPM MAE / max / corr | VORP MAE / max / corr |
| --- | --- | --- | --- | --- | --- |
| Clean full-season | 164 | 0.37 / 1.26 / 0.995 | 0.25 / 0.92 / 0.998 | 0.15 / 0.72 / 0.988 | 0.21 / 0.78 / 0.997 |
| Single team, under 1,000 minutes | 10 | 0.37 / 1.13 / 0.970 | 0.20 / 0.39 / 0.994 | 0.18 / 0.99 / 0.947 | 0.05 / 0.16 / 0.987 |
| Multi-team totals | 12 | 0.41 / 0.98 / 0.989 | 0.20 / 0.66 / 0.998 | 0.26 / 0.51 / 0.922 | 0.18 / 0.42 / 0.990 |
| Multi-team stints | 24 | 0.56 / 2.19 / 0.982 | 0.28 / 1.37 / 0.994 | 0.31 / 0.82 / 0.927 | 0.09 / 0.33 / 0.990 |
| All rows | 210 | 0.40 / 2.19 / 0.994 | 0.24 / 1.37 / 0.997 | 0.18 / 0.99 / 0.982 | 0.19 / 0.78 / 0.997 |

**Falsification fired.** In the clean stratum, 51% of BPM differences exceed 0.3, so #339 requires a diagnosis. The mean clean difference is small (+0.09 BPM), but its spread follows usage: high-volume scorers come out higher in BIL and low-usage players lower.

### Attribution

**1. Most of the gap is a usage-shaped difference in the adjusted-points term (Inferred: probably baseline B, Unknown 1).**
- **The term.** The adjusted-points shift is TSA100·(B − team PPTSA) (spec §3.5). It enters raw BPM with coefficient 0.860 and raw OBPM with 0.605. After the team adjustment, a change in that term moves player i by k·x, where x is the player's TSA per 100 minus the team's TSA per 100 player-possessions.
- **The test.** If the gap enters through this term, the BPM and OBPM slopes on x must stand in the ratio 0.860 : 0.605. The DBPM slope (0.0126) adds no independent evidence: BIL's DBPM is BPM − OBPM, so it follows by algebra.

| | corr(diff, x) | slope k | k / adj_pts coefficient (implied ΔB, BIL − B-Ref) | uncentered R² | MAE before → after removing k·x | share > 0.3 after |
| --- | --- | --- | --- | --- | --- | --- |
| BPM | 0.83 | 0.0424 | 0.0493 | 0.61 | 0.37 → 0.24 | 29% |
| OBPM | 0.82 | 0.0298 | 0.0492 | 0.67 | 0.25 → 0.14 | 7% |

- **Result.** The two implied shifts agree to within 0.0001, so the usage-shaped gap enters through the adjusted-points term.
- **Why B is the likely cause.** B is the registered unknown in that term, and the S8 worked example points the same way: S8 adjusts LeBron's 2016–17 points by −4.5 per 100, while BIL's shift is −2.42.
- **What the test cannot separate.** Any other difference in that term that scales with relative TSA100 would pass it too. Examples are a league-relative baseline or a different team-PPTSA definition. This audit did not separate those.
- **Not adopted.** The implied ΔB of about 0.05 points per adjusted shot attempt is not adopted. Adopting it would calibrate B against published BPM, which spec §6 forbids. Any change to B needs a registered rationale that does not use these numbers, and `bpm-freeze-v2` must not use it.

**2. The residual is unexplained.**
- **Size.** After removing k·x, the clean BPM residual has MAE 0.24 and mean −0.11, and 29% of rows still exceed 0.3.
- **Ad hoc checks, not in the JSON:** the residual leans negative for high-steal players and shows no position-band pattern.
- **Candidate causes (Inferred, untested):**
  - S8's game-level summation: B-Ref's BPM since 1985 is "summed-up game level values". That is out of scope in spec §1, and BIL computes season-level values.
  - The team target T (Unknown 3).
  - The possession estimator (NBA `poss` vs B-Ref's box estimate, spec §3.1).
- **Possession reconciliation** was run afterwards, in #433. See [Possession reconciliation](#possession-reconciliation-433).
- **Rounding** to 0.1 adds only about 0.025 to MAE.
- **Multi-team stints** show the largest BPM gaps: MAE 0.56. Short stints magnify differences in team context and in stint attribution (Unknown 10).

**3. No formula defect was found.** The usage-shaped component sits in a registered-unknown term. Nothing here points to an arithmetic error, a sign error or a wrong coefficient. The OBPM AST coefficient at position 5 (Unknown 2) has a weak check: the mean OBPM residual for position ≥ 3.5 is −0.05, which does not contradict the constant reading.

**Limits:**
- The sample is 17 players' careers, so rows are clustered and correlations and R² overstate the effective sample size.
- After possession reconciliation (#433), a smaller residual remains.
- #339 closes on the agreement report and on the attribution of the main component.

### Possession reconciliation (#433)

**The rebuild.** #339's falsification applies "after reconciling possession-count definitions". `scripts/bpm_possession_variant.py` rebuilds descriptive `bpm2` with the frozen v4 SQL and changes only the possessions.
- **Team possessions:** Basketball-Reference's box estimate per game, averaged over both teams (Documented, B-Ref glossary): 0.5·Σ(FGA + 0.4·FTA − 1.07·ORB/(ORB + Opp DRB)·(FGA − FG) + TOV).
- **Player possessions:** Poss × MP / (team MP/5).
- **Unchanged:** B, L̄ and every constant.
- **Storage:** the build is a private scratch build (`bpm-poss-variant-v1`, at `dd60871`), and its aggregates are in [bpm-possession-variant-audit-v1.json](bpm-possession-variant-audit-v1.json).
- **Policy:** this is a diagnostic only. The published values select nothing, and v4 and `bpm-freeze-v2` are untouched.
- **Consistent regressor:** the audit's regressor x now uses the audited build's own possessions. Rerunning it on v4 reproduces the v4 JSON byte for byte.

| Clean full-season (n = 164) | NBA possessions (v4) | Box-estimate possessions |
| --- | --- | --- |
| BPM MAE / max / corr | 0.37 / 1.26 / 0.995 | 0.45 / 1.33 / 0.995 |
| BPM mean diff (BIL − B-Ref) | +0.09 | +0.19 |
| Share of BPM diffs > 0.3 | 51% | 62% |
| corr(diff, x), BPM / OBPM | 0.83 / 0.82 | 0.92 / 0.94 |
| Implied ΔB, BPM / OBPM | 0.049 / 0.049 | 0.066 / 0.066 |
| Uncentered R² of k·x, BPM / OBPM | 0.61 / 0.67 | 0.84 / 0.90 |
| BPM residual after k·x: MAE / share > 0.3 | 0.24 / 29% | 0.17 / 15% |
| OBPM residual after k·x: MAE / share > 0.3 | 0.14 / 7% | 0.09 / 2% |

**Reading (Inferred).**
- **Raw agreement gets worse.** In 2016–17, box-estimated team possessions are 0.6% fewer than NBA possessions, and player possessions are 1.6% fewer. The extra 1.1% comes from the NBA player `poss` column itself: in v4 it sums to about 1.06% more than 5 × team possessions in every season checked, a small discovery about the inputs. The variant forces exactly 5×. Player per-100 rates therefore rise about 1.7%, which widens the usage-shaped gap.
- **The structure gets cleaner.** Once possessions match B-Ref's definition, the centered correlation of the differences with x rises from 0.83 to 0.92 (BPM) and from 0.82 to 0.94 (OBPM). The single adjusted-points term explains 84% and 90% of them (uncentered R², which also absorbs the +0.19 mean offset). BPM and OBPM imply the same ΔB, 0.066. The S8 LeBron cell implies 0.073, so the two are now closer.
- **Conclusion.** After possession reconciliation, the falsification still fires on raw differences. The pattern is consistent with a different value of the unpublished baseline B (Unknown 1), and no formula defect was found. This rests on one through-origin regressor and 17 clustered careers. The implied ΔB is **not adopted**; adopting it would be calibration against published BPM (spec §6).
- **What remains.** The residual is MAE 0.17, with 15% of rows above 0.3 and a mean of −0.08. Game-level summation and the team target T (Unknown 3) remain untested candidates.
- **Not run:** a game-level-summed variant (S8 Coverage). It is out of scope in spec §1 and would need a spec amendment first.

## v2 rescore on `bpm-rating-v4` (#414)

`bpm-rating-v4` fixes the one-sided L̄ and the missing post-season cutoff (#414). It was rescored under [bpm-freeze-v2.json](bpm-freeze-v2.json), committed at `eef948c` before scoring. The results are in [bpm-validation-v2.json](bpm-validation-v2.json). The harness includes the #403 decomposition and the secondary `context_calibrated` view (ADR-0058). `context_matched` stays primary.

**Disclosure.** Every 2023–26 outcome scored here had already been seen under v1. The v4 changes came from structural review, not from outcomes. Nothing in the v4 build was changed after #339's published-BPM audit or #403's decomposition, so `bpm2` still has no fitted or tuned value. v2 is a robustness check of v1 on the corrected ratings, not fresh evidence (Experimental).

**Erratum in the freeze record.** The `spec_amendment` field of `bpm-freeze-v2.json` repeats v1-era wording: "No outcome … was scored then or before this freeze". That is not true of v2. The record's `rescore_disclosure` field governs. The generator text lives inside the frozen closure, so it will be reworded at the next freeze. **(Resolved in v3, #505/ADR-0071:** `bpm-freeze-v3.json` mechanically rebinds only the `pilot_sources.py` hash changed by #491, and its `spec_amendment` now states the v1 timing correctly.)

**Result: every v1 conclusion stands.**
- Across both cohorts and all periods, no ablation or head-to-head verdict changed. The largest change in a paired delta is 0.019.
- Native `bpm2` possession MSE moved by at most 0.02: Gold all-period 14,296.61 → 14,296.62.
- Shared `context_matched` MSEs agree with v1 to within 0.01; the largest gap is 0.007, for `carry_none`. Centering removes v4's league-level L̄ shift.
- Raw-BPM drift is identical to v1 (range 2.37), because the L̄ fix acts after raw BPM.
- Gold `bpm2` − `lebron`: +3.81 [+0.72, +6.76], still worse.

**Decomposition (#403; mean error = y − prediction):**
- **Gold regular season.** `bpm2` has a larger centering offset than every non-BPM comparator: mean error −5.35 under `context_matched`, against −3.43 for DARKO and +1.77 for `hca`. Some BPM ablations are larger still: `t_off` −7.26, `carry_none` −5.72, `pts_*` −5.57.
- **`context_calibrated` (secondary).** Gold `bpm2` MSE falls from 14,293.11 to 14,267.61, mean error +1.76. It still trails every non-BPM rating comparator: DARKO 14,256.41, OpenRAPM 14,260.40, LEBRON 14,261.68, EI 14,262.74 and `pipm_classic` 14,266.91. It is ahead of `team_daily` (14,277.64) and `hca`.
- **Caveat on that view.** ADR-0058 records that this view leaves arm-specific leftover bias and can reorder arms. Treat calibrated rankings as indicative only.
- **Gold playoffs.** The calibrated `bpm2` mean error is −3.21. Starter-heavy lineups keep part of the bias.

## Reproduce

```sh
uv run python scripts/bpm_manual_audit.py data/raw/external/bpm/manual-audit-sample.csv \
  data/processed/bpm-rating-v4 docs/research/bpm-manual-audit-v1.json   # #339, private table
uv run python scripts/bpm_possession_variant.py data data/processed/bpm-poss-variant-v1 \
  --seasons $(seq 2003 2025)   # #433 scratch build, then audit it as above
uv run python -m bil.models.bpm.validation score --output <dir>/native   # checks the freeze first
uv run python -m bil.models.bpm.validation shared --exports <dir>/native --output <dir>/shared
uv run python -m bil.models.bpm.report --run <dir> --output docs/research/bpm-validation-v2.json
```

**At HEAD** the defaults read `data/processed/bpm-rating-v4` and `bpm-freeze-v3.json` (the #505 mechanical rebind of v2, ADR-0071; v2 remains the record of the rescore above), and the commands above reproduce the v2 rescore into `data/processed/bpm-validation-v2`. Report it with `--output docs/research/bpm-validation-v2.json`. The v1 results need a clean-tree replay at the v1 freeze commit `ac28c26`, which reads `bpm-rating-v3`. Both validation builds are private. `bil.models.bpm.report` is outside the frozen code closure, and `bil.models.bpm.validation` does not import it.
