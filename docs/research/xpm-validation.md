# xPM validation on the M11 harness (#355)

This is the preregistered validation of [specification §7](xpm-methodology.md#7-preregistered-evaluation-for-355), run on the M11 harness. The ratings are the private `xpm-stack-v2` build ([xpm-stack.md](xpm-stack.md)). The freeze record is [xpm-freeze-v1.json](xpm-freeze-v1.json), committed at `f294cf0` before any outcome dated 2023-07-01 or later was scored. The run used that commit's source tree and freeze hash `cb1b88a9…36cc`. **Since #414** changed BPM code in its import closure, the freeze is historical at HEAD: `check_freeze` refuses there, and a rerun replays at `f294cf0` (or the equivalent squash commit `f6aae53`). The machine-readable results are in [xpm-validation-v1.json](xpm-validation-v1.json), built by `bil.models.xpm.report` from the private run outputs.

**Superseded diagnostic (#428).** The corrected v2 pipeline (#425–#427, ADR-0061) is validated in [xpm-validation-v2.md](xpm-validation-v2.md). Every mechanism verdict on its decision metric below reproduces there. One secondary game-view verdict does not: `ctx-base`, worse in Gold here, is inconclusive in v2. With the back-to-back term matched, and in the calibrated shared possession view, the external comparison with DARKO is no longer significant in Gold. This v1 record is unchanged.

**Evidence class.** Every result is **Experimental**:
- Gold 2023–25 was previously inspected and Silver 2025–26 is development-exposed (ADR-0051).
- Every fitted quantity (RAPM hyperparameters, prior α, stack weights, h, b̂, the stability ridge) uses data before 2023-07-01. γ, γ′, the ridge strength and the native game-view margin heads were fit on games that include 2021–23, so they carry the development-period label.
- Every arm except `b2b-refit` and `b2b-off` scores its native game view with the forecast-layer B2B coefficient −1.70 and carries the overlapping-external-constant label: X2 fit that constant on 2016–17 to 2025–26, which overlaps both evaluation cohorts.
- No published xPM, EPM or other output was used. The optional post-freeze agreement diagnostic against published XPM ratings was **not done**.
- Nothing was tuned on Gold or Silver. Any "better" verdict is a statement about these two cohorts only.

## Design

| Item | Value |
| --- | --- |
| Arms | `xpm` (primary), `w2-0`, `w2-50`, `raw`, `ctx-base`, `prior-box`, `stack-poss`, `static`. Game-layer variants of `xpm`: `overlap-off`, `overlap-cos`, `b2b-refit`, `b2b-off`. |
| Not run | `gt-weight` and `foul-wide` (see [Not done](#not-done)). |
| Native possession predictor (decides luck, game state, prior, refresh) | level + ΣoXPM(offense) − ΣdXPM(defense), per 100. The level is M11's lag-1 LEBRON v2 `classic_A` `recent:30` head, reused without reselection. No context or home term. Unrated players get 0. |
| Native game view (decides stack objective, overlap, B2B, external claim) | The #354 forecast table's team-game signal, (pace/100)·(T_home − T_away) + home edge, with T = core − γ·penalty + b·B2B and unrated projected minutes at −2 per 100. An OLS margin head with Gaussian scale per scored layer, fit on the 2021–22 and 2022–23 regular-season games on the b̂ layer. Scored on M11's projected-minutes game keys. The heads are in-sample on 2021–23 signals, whose pre-2023 parents were shrunk onto the 2022–23 weights by the stability ridge, so the 2021–23 fit is optimistic and the head carries the development label. |
| Shared M11 views (secondary) | `bil.evaluation.m11_run.run` on canonical exports, with `xpm*` unrated minutes at −2 through a wrapper of the canonical loader (no harness edit). |
| Scored | DARKO's exact possessions and games. Gold: 418,479 possessions in 2,423 games, 2,455 game keys. Silver: 210,318 possessions in 1,221 games, 1,225 game keys. Unrated player slots in the native view: 1,395 (Gold) and 956 (Silver) for `xpm`. |
| Decision rule | An arm improves only if the game-clustered 95% interval (2,000 resamples, seed 2023) of the paired difference (arm − `xpm` or model − reference) lies entirely below 0. No multiplicity correction. |
| Run | Native: 40 s, 2.1 GiB peak. Shared: 74 s, 2.0 GiB peak (from the run outputs). |

**Reading the ablation tables.** Every delta is *arm minus `xpm`*, so a negative delta means the arm predicts better than the primary. An arm is "better" only if its whole game-clustered interval is below 0, "worse" if the whole interval is above 0. An `xpm` mechanism counts as a gain only if the ablation arm is **worse** on the decision metric in Gold (an Original reading of §7's "improve their decision metric in Gold"). `xpm` keeps its registered design regardless (project plan rule 3).

## Decision summary (Gold decides; Silver reported alongside)

Possession-MSE deltas are points² per 100 possessions in the native view (all regular-season possessions). Game deltas are margin MSE in points² per game in the native game view, game-clustered 95% interval. Bold marks an interval that excludes 0.

| Mechanism | Arm | Decision metric | Gold Δ vs `xpm` | Silver Δ vs `xpm` | `xpm` mechanism in Gold |
| --- | --- | --- | --- | --- | --- |
| 2PA luck 25% vs 0% | `w2-0` | possession MSE | -0.22 [-0.54, +0.09] inconclusive | -0.18 [-0.62, +0.24] inconclusive | no gain shown (inconclusive) |
| 2PA luck 25% vs 50% | `w2-50` | possession MSE | **+0.88 [+0.52, +1.26]** worse | **+0.79 [+0.29, +1.32]** worse | gain (arm is worse) |
| Luck adjustment vs raw | `raw` | possession MSE | **+2.00 [+0.93, +3.06]** worse | +0.81 [-0.73, +2.46] inconclusive | gain (arm is worse) |
| Full game-state controls | `ctx-base` | possession MSE | -0.06 [-0.15, +0.04] inconclusive | -0.05 [-0.17, +0.07] inconclusive | no gain shown (inconclusive) |
| Demographic, draft, height prior | `prior-box` | possession MSE | -0.09 [-0.26, +0.08] inconclusive | -0.18 [-0.45, +0.10] inconclusive | no gain shown (inconclusive) |
| In-season refresh | `static` | possession MSE | **+5.44 [+3.94, +6.91]** worse | **+7.47 [+5.40, +9.61]** worse | gain (arm is worse) |
| Future-margin vs possession tuning | `stack-poss` | game margin MSE | **+1.02 [+0.15, +1.97]** worse | **+1.78 [+0.41, +3.16]** worse | gain (arm is worse) |
| Overlap penalty (load) | `overlap-off` | game margin MSE | +0.00 [+0.00, +0.00] inconclusive | +0.00 [+0.00, +0.00] inconclusive | no gain (identical to `xpm`: γ = 0) |
| Overlap penalty (cosine, experimental) | `overlap-cos` | game margin MSE | -0.07 [-0.55, +0.43] inconclusive | **-0.84 [-1.52, -0.18]** better | no gain shown (inconclusive) |
| B2B −1.70 vs b̂ | `b2b-refit` | game margin MSE | -0.16 [-0.37, +0.05] inconclusive | +0.06 [-0.25, +0.38] inconclusive | no gain shown (inconclusive) |
| B2B −1.70 vs off | `b2b-off` | game margin MSE | **+1.80 [+0.79, +2.83]** worse | +0.73 [-0.84, +2.29] inconclusive | gain (arm is worse) |

Two direction reversals worth stating plainly. First, `stack-poss` is **better** than `xpm` on possession MSE in Gold (-1.60 [-2.29, -0.87]) and Silver (-2.37 [-3.41, -1.31]), which is its own objective, but worse on the decision metric for the stack objective, game margin MSE. So future-margin tuning shows a Gold gain on its own metric and loses on possession prediction. Second, `prior-box` and `w2-0` are **better** than `xpm` on Gold game margin MSE (-0.45 [-0.77, -0.15] and -0.62 [-1.13, -0.13]), which is not their decision metric (§7 assigns them to possession MSE, where they are inconclusive), and neither is better on Silver game MSE. They are reported as secondary readings, not as reasons to change the primary.

### Baselines, external claim and falsification checks

| Check | Gold | Silver | Reading |
| --- | --- | --- | --- |
| `xpm` − `hca`, possession MSE (shared matched view) | **-38.19 [-42.06, -34.49]** better | **-38.74 [-43.91, -33.72]** better | `xpm` beats `hca` |
| `xpm` − `hca`, game margin MSE | **-53.78 [-61.80, -46.13]** better | **-60.57 [-72.45, -48.15]** better | `xpm` beats `hca` |
| `xpm` − `team_daily`, game margin MSE | **-4.77 [-8.14, -1.48]** better | -2.15 [-6.87, +2.37] inconclusive | beats it in Gold; inconclusive in Silver |
| `xpm` − `darko_dpm`, game margin MSE (external claim) | **-3.92 [-6.77, -1.13]** better | **-7.56 [-11.86, -3.26]** better | native view only: better in both cohorts. In the shared ratings-only view the Gold difference is not significant (see below) |
| `xpm` − `ei_daily`, game margin MSE | **-4.63 [-7.44, -1.99]** better | **-8.27 [-12.24, -4.23]** better | better than BIL's R1 EPM replication (`ei_daily`), which says nothing about published EPM |
| `xpm` − `lebron`, possession MSE (native) | **-4.89 [-7.37, -2.47]** better | -0.70 [-4.41, +2.63] inconclusive | better in Gold, inconclusive in Silver |
| Luck drift, `w25` (max abs over 2023–24 to 2025–26) | 0.080 per 100 | | below 0.2 in every season and weight; nothing flagged |
| Stack instability (§3.6) | in-season margin-tuned stack tripped the rule before the freeze | | both weight sets are in [xpm-stack-v2.json](xpm-stack-v2.json) and the freeze record |

The luck rows read as follows: the 25% 2PA weight does not count as an xPM gain over FT+3PA-only (`w2-0` is inconclusive on possession MSE and better on Gold game MSE). The luck adjustment as a whole beats raw targets in Gold, and 25% beats 50%.

Caveats on the external-claim row. `xpm`'s native game view uses the forecast layer with B2B −1.70 (an external constant fit on overlapping seasons), #39 projected minutes and its own margin head fit on 2021–23; `darko_dpm` and `ei_daily` go through M11's shared game view, which has no B2B term. The shared ratings-only comparison in [Shared M11 views](#shared-m11-views) removes that layer: the projected-minutes `xpm` − `darko_dpm` RMSE difference is -0.074 [-0.164, +0.021] in Gold (includes 0) and -0.228 [-0.365, -0.094] in Silver. Since `b2b-refit` is indistinguishable from `xpm` in Gold, the native advantage is not attributable to the −1.70 constant (the native and shared views also differ in heads and minutes source). This is a statement about BIL's replication, not about xPM itself.

## Native possession view

Possession MSE against unadjusted actual points, lower is better. DARKO and EI native heads include a fitted context term, so they are shown without a verdict.

| Model | Gold all | Gold days 0–14 | Gold after day 14 | Silver all | Silver days 0–14 | Silver after day 14 |
| --- | --- | --- | --- | --- | --- | --- |
| `darko_dpm` | 14,256.19 | 14,165.26 | 14,264.84 | 14,283.76 | 14,304.54 | 14,281.73 |
| `ei_daily` | 14,257.77 | 14,170.93 | 14,266.03 | 14,285.90 | 14,306.04 | 14,283.94 |
| `xpm-stack-poss` | 14,286.32 | 14,196.55 | 14,294.86 | 14,317.26 | 14,326.25 | 14,316.39 |
| `xpm-w2-0` | 14,287.69 | 14,196.68 | 14,296.36 | 14,319.46 | 14,329.25 | 14,318.50 |
| `xpm-prior-box` | 14,287.83 | 14,197.69 | 14,296.41 | 14,319.46 | 14,328.80 | 14,318.54 |
| `xpm-ctx-base` | 14,287.86 | 14,197.48 | 14,296.46 | 14,319.59 | 14,329.04 | 14,318.67 |
| **`xpm`** | 14,287.92 | 14,197.56 | 14,296.51 | 14,319.64 | 14,329.04 | 14,318.72 |
| `xpm-w2-50` | 14,288.80 | 14,199.52 | 14,297.29 | 14,320.42 | 14,328.95 | 14,319.59 |
| `xpm-raw` | 14,289.91 | 14,199.74 | 14,298.49 | 14,320.45 | 14,330.25 | 14,319.49 |
| `openrapm` | 14,291.99 | 14,205.83 | 14,300.19 | 14,318.92 | 14,327.16 | 14,318.12 |
| `lebron` | 14,292.81 | 14,213.49 | 14,300.36 | 14,320.33 | 14,348.72 | 14,317.56 |
| `xpm-static` | 14,293.36 | 14,195.37 | 14,302.68 | 14,327.11 | 14,327.36 | 14,327.09 |
| `lebron_native` | 14,293.38 | 14,224.29 | 14,299.95 | 14,319.92 | 14,339.98 | 14,317.96 |
| `bpm_bpm2` | 14,296.61 | 14,211.48 | 14,304.71 | 14,328.77 | 14,338.24 | 14,327.84 |
| `pipm_classic` | 14,298.88 | 14,277.74 | 14,300.89 | 14,329.08 | 14,402.00 | 14,321.96 |

Gold has 418,479 possessions in 2,423 games (36,367 in 210 games in days 0–14). Silver has 210,318 in 1,221 (18,708 in 108 in days 0–14).

### Ablations, arm minus `xpm`

| Arm | Gold all | Gold days 0–14 | Gold after day 14 | Silver all | Silver days 0–14 | Silver after day 14 |
| --- | --- | --- | --- | --- | --- | --- |
| `w2-0` | -0.22 [-0.54, +0.09] inconclusive | **-0.88 [-1.65, -0.15]** better | -0.16 [-0.48, +0.18] inconclusive | -0.18 [-0.62, +0.24] inconclusive | +0.22 [-0.90, +1.34] inconclusive | -0.22 [-0.70, +0.22] inconclusive |
| `w2-50` | **+0.88 [+0.52, +1.26]** worse | **+1.96 [+0.95, +2.98]** worse | **+0.78 [+0.36, +1.18]** worse | **+0.79 [+0.29, +1.32]** worse | -0.09 [-1.51, +1.26] inconclusive | **+0.88 [+0.32, +1.45]** worse |
| `raw` | **+2.00 [+0.93, +3.06]** worse | +2.18 [-0.86, +5.00] inconclusive | **+1.98 [+0.82, +3.16]** worse | +0.81 [-0.73, +2.46] inconclusive | +1.22 [-2.45, +4.79] inconclusive | +0.77 [-0.84, +2.51] inconclusive |
| `ctx-base` | -0.06 [-0.15, +0.04] inconclusive | -0.08 [-0.36, +0.18] inconclusive | -0.06 [-0.15, +0.05] inconclusive | -0.05 [-0.17, +0.07] inconclusive | +0.01 [-0.33, +0.35] inconclusive | -0.05 [-0.18, +0.09] inconclusive |
| `prior-box` | -0.09 [-0.26, +0.08] inconclusive | +0.13 [-0.52, +0.74] inconclusive | -0.11 [-0.28, +0.07] inconclusive | -0.18 [-0.45, +0.10] inconclusive | -0.24 [-1.19, +0.72] inconclusive | -0.17 [-0.46, +0.13] inconclusive |
| `static` | **+5.44 [+3.94, +6.91]** worse | -2.19 [-4.88, +0.56] inconclusive | **+6.17 [+4.43, +7.71]** worse | **+7.47 [+5.40, +9.61]** worse | -1.68 [-5.47, +2.23] inconclusive | **+8.37 [+6.11, +10.60]** worse |
| `stack-poss` | **-1.60 [-2.29, -0.87]** better | -1.01 [-3.39, +1.29] inconclusive | **-1.66 [-2.40, -0.89]** better | **-2.37 [-3.41, -1.31]** better | -2.78 [-5.83, +0.27] inconclusive | **-2.33 [-3.42, -1.29]** better |

Days 0–14 and after day 14 are reported and do not decide.

### Structural head-to-heads, `xpm` minus comparator

| Pair | Gold all | Gold days 0–14 | Gold after day 14 | Silver all |
| --- | --- | --- | --- | --- |
| `lebron` (lag-1) | **-4.89 [-7.37, -2.47]** better | **-15.93 [-24.96, -6.51]** better | **-3.84 [-6.28, -1.32]** better | -0.70 [-4.41, +2.63] inconclusive |
| `lebron_native` (same-day) | **-5.46 [-7.86, -2.97]** better | **-26.73 [-36.91, -16.48]** better | **-3.44 [-5.88, -1.04]** better | -0.28 [-4.06, +3.03] inconclusive |
| `openrapm` | **-4.07 [-6.49, -1.71]** better | -8.27 [-16.69, +0.23] inconclusive | **-3.67 [-6.15, -1.34]** better | +0.71 [-3.67, +5.17] inconclusive |
| `bpm_bpm2` | **-8.70 [-12.04, -5.22]** better | **-13.92 [-25.54, -0.93]** better | **-8.20 [-11.72, -4.77]** better | **-9.13 [-14.71, -4.10]** better |
| `pipm_classic` | **-10.97 [-14.43, -7.45]** better | **-80.18 [-103.70, -57.11]** better | **-4.38 [-7.29, -1.37]** better | **-9.45 [-14.71, -4.54]** better |

### Rookie, low-minute, established and traded slices (native)

Possession MSE on the slices from the M11 harness's segment rule. `rookie` is a possession with any rookie on the floor, `low_minute` any player who averaged under 15 minutes the previous season, `traded` any player after a mid-season team change. `xpm` minus `lebron` in the last columns.

| Slice | Gold possessions | Gold `xpm` | Gold `lebron` | Gold `xpm` − `lebron` | Silver possessions | Silver `xpm` | Silver `lebron` | Silver `xpm` − `lebron` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rookie | 234,037 | 14,238.45 | 14,242.42 | **-3.97 [-7.19, -0.94]** better | 127,151 | 14,307.73 | 14,306.31 | +1.42 [-3.02, +5.88] inconclusive |
| low_minute | 256,961 | 14,328.86 | 14,331.37 | -2.52 [-5.61, +0.34] inconclusive | 157,805 | 14,344.22 | 14,343.17 | +1.04 [-3.01, +5.21] inconclusive |
| established | 184,442 | 14,350.68 | 14,356.75 | **-6.07 [-9.77, -2.29]** better | 83,167 | 14,337.84 | 14,341.78 | -3.94 [-9.85, +2.07] inconclusive |
| traded | 130,703 | 14,256.22 | 14,259.77 | -3.55 [-7.65, +0.54] inconclusive | 51,482 | 14,312.82 | 14,307.53 | +5.29 [-1.93, +12.49] inconclusive |

Arm ablations on the rookie and low-minute slices (arm minus `xpm`):

| Arm | Gold rookie Δ | Gold low-minute Δ | Silver rookie Δ | Silver low-minute Δ |
| --- | --- | --- | --- | --- |
| `w2-0` | -0.17 [-0.59, +0.28] inconclusive | -0.06 [-0.44, +0.35] inconclusive | -0.15 [-0.68, +0.38] inconclusive | -0.17 [-0.64, +0.31] inconclusive |
| `w2-50` | **+0.89 [+0.32, +1.40]** worse | **+0.73 [+0.22, +1.21]** worse | **+0.84 [+0.18, +1.50]** worse | **+0.83 [+0.21, +1.44]** worse |
| `raw` | **+2.54 [+1.06, +4.06]** worse | **+1.84 [+0.41, +3.30]** worse | +0.81 [-1.34, +3.03] inconclusive | +1.18 [-0.61, +3.13] inconclusive |
| `ctx-base` | -0.09 [-0.22, +0.05] inconclusive | -0.11 [-0.24, +0.01] inconclusive | +0.01 [-0.17, +0.18] inconclusive | -0.06 [-0.21, +0.09] inconclusive |
| `prior-box` | -0.14 [-0.39, +0.08] inconclusive | -0.15 [-0.37, +0.07] inconclusive | -0.30 [-0.70, +0.10] inconclusive | -0.19 [-0.51, +0.14] inconclusive |
| `static` | **+7.30 [+5.19, +9.42]** worse | **+5.85 [+3.91, +7.79]** worse | **+8.59 [+5.70, +11.46]** worse | **+8.17 [+5.70, +10.60]** worse |
| `stack-poss` | **-2.78 [-3.78, -1.77]** better | **-1.80 [-2.75, -0.85]** better | **-2.70 [-4.13, -1.26]** better | **-2.36 [-3.57, -1.14]** better |

Shared-view slices (context matched, `xpm` minus reference) are in [Shared M11 views](#shared-m11-views).

### By season

| Season | `xpm` | `lebron` | `darko_dpm` | `ei_daily` | `xpm` − `lebron` |
| --- | --- | --- | --- | --- | --- |
| 2023-24 | 14,190.25 | 14,195.33 | 14,156.38 | 14,156.93 | **-5.08 [-8.57, -1.82]** better |
| 2024-25 | 14,386.60 | 14,391.31 | 14,357.04 | 14,359.65 | **-4.71 [-8.04, -1.38]** better |
| 2025-26 | 14,319.64 | 14,320.33 | 14,283.76 | 14,285.90 | -0.70 [-4.41, +2.63] inconclusive |

## Native game view (projected minutes)

Margin MSE in points² per game on M11's projected-minutes game keys, lower is better. The `xpm` row is the primary. Log loss, Brier and calibration come from the same predictions. Calibration is a logistic fit of outcomes on the predicted log-odds: the ideal intercept is 0 and slope 1.

| Model | Gold MSE | Gold RMSE | Gold log loss | Gold Brier | Gold cal. intercept | Gold cal. slope | Silver MSE | Silver RMSE | Silver log loss | Silver Brier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `xpm-w2-0` | 193.17 | 13.899 | 0.5993 | 0.2066 | -0.050 | 1.182 | 208.82 | 14.451 | 0.5960 | 0.2048 |
| `xpm-prior-box` | 193.34 | 13.905 | 0.5993 | 0.2067 | -0.049 | 1.175 | 209.21 | 14.464 | 0.5968 | 0.2051 |
| `xpm-raw` | 193.43 | 13.908 | 0.5995 | 0.2066 | -0.060 | 1.224 | 210.87 | 14.521 | 0.6000 | 0.2066 |
| `xpm-b2b-refit` | 193.64 | 13.915 | 0.5998 | 0.2069 | -0.053 | 1.185 | 209.44 | 14.472 | 0.5976 | 0.2055 |
| `xpm-overlap-cos` | 193.72 | 13.918 | 0.6004 | 0.2071 | -0.053 | 1.201 | 208.54 | 14.441 | 0.5963 | 0.2050 |
| **`xpm`** | 193.79 | 13.921 | 0.6001 | 0.2070 | -0.053 | 1.188 | 209.38 | 14.470 | 0.5973 | 0.2053 |
| `xpm-overlap-off` | 193.79 | 13.921 | 0.6001 | 0.2070 | -0.053 | 1.188 | 209.38 | 14.470 | 0.5973 | 0.2053 |
| `xpm-ctx-base` | 193.93 | 13.926 | 0.6004 | 0.2071 | -0.053 | 1.190 | 209.29 | 14.467 | 0.5972 | 0.2053 |
| `xpm-stack-poss` | 194.82 | 13.958 | 0.6016 | 0.2076 | -0.058 | 1.205 | 211.16 | 14.531 | 0.5995 | 0.2063 |
| `xpm-w2-50` | 195.16 | 13.970 | 0.6020 | 0.2079 | -0.058 | 1.205 | 210.84 | 14.521 | 0.5997 | 0.2064 |
| `bpm_bpm2` | 195.45 | 13.980 | 0.6045 | 0.2087 | -0.075 | 1.188 | 210.23 | 14.499 | 0.5937 | 0.2034 |
| `xpm-b2b-off` | 195.60 | 13.986 | 0.6032 | 0.2084 | -0.048 | 1.168 | 210.11 | 14.495 | 0.5975 | 0.2053 |
| `openrapm` | 196.27 | 14.010 | 0.6065 | 0.2096 | -0.071 | 1.151 | 208.32 | 14.433 | 0.5870 | 0.2010 |
| `lebron` | 197.55 | 14.055 | 0.6086 | 0.2106 | -0.066 | 1.132 | 215.32 | 14.674 | 0.6032 | 0.2076 |
| `darko_dpm` | 197.71 | 14.061 | 0.6075 | 0.2102 | -0.100 | 1.282 | 216.93 | 14.729 | 0.6073 | 0.2095 |
| `ei_daily` | 198.42 | 14.086 | 0.6078 | 0.2104 | -0.087 | 1.228 | 217.65 | 14.753 | 0.6111 | 0.2111 |
| `team_daily` | 198.57 | 14.091 | 0.6097 | 0.2113 | -0.083 | 1.165 | 211.53 | 14.544 | 0.5948 | 0.2036 |
| `xpm-static` | 204.21 | 14.290 | 0.6167 | 0.2140 | -0.080 | 1.310 | 227.04 | 15.068 | 0.6247 | 0.2175 |
| `pipm_classic` | 206.20 | 14.360 | 0.6244 | 0.2170 | -0.130 | 1.385 | 224.71 | 14.990 | 0.6160 | 0.2130 |
| `hca` | 247.58 | 15.735 | 0.6897 | 0.2483 | +0.167 | 0.037 | 269.95 | 16.430 | 0.6873 | 0.2471 |

Gold has 2,455 games and Silver 1,225. The `xpm-` variants share `xpm`'s ratings and differ only in the forecast layer. `overlap-off` equals `xpm` exactly because γ for `overlap-load` fit to 0.

### Game ablations and head-to-heads, model minus reference

Margin MSE delta with game-clustered (decides) and week-clustered intervals. References are `xpm` for the arms and variants, and the named comparator otherwise.

| Pair | Gold, game-clustered | Gold, week-clustered | Silver, game-clustered | Silver, week-clustered |
| --- | --- | --- | --- | --- |
| `xpm-w2-0` − `xpm` | **-0.62 [-1.13, -0.13]** better | -0.62 [-1.06, -0.21] better | -0.56 [-1.18, +0.07] inconclusive | -0.56 [-1.20, +0.07] inconclusive |
| `xpm-w2-50` − `xpm` | **+1.37 [+0.78, +2.00]** worse | +1.37 [+0.84, +1.92] worse | **+1.47 [+0.61, +2.36]** worse | +1.47 [+0.39, +2.65] worse |
| `xpm-raw` − `xpm` | -0.37 [-2.43, +1.68] inconclusive | -0.37 [-2.40, +1.54] inconclusive | +1.49 [-1.29, +4.37] inconclusive | +1.49 [-0.82, +4.03] inconclusive |
| `xpm-ctx-base` − `xpm` | **+0.13 [+0.00, +0.26]** worse | +0.13 [+0.00, +0.26] worse | -0.09 [-0.26, +0.09] inconclusive | -0.09 [-0.24, +0.05] inconclusive |
| `xpm-prior-box` − `xpm` | **-0.45 [-0.77, -0.15]** better | -0.45 [-0.74, -0.17] better | -0.17 [-0.77, +0.42] inconclusive | -0.17 [-0.82, +0.44] inconclusive |
| `xpm-static` − `xpm` | **+10.42 [+7.24, +13.65]** worse | +10.42 [+6.93, +13.59] worse | **+17.66 [+13.06, +22.63]** worse | +17.66 [+11.54, +24.21] worse |
| `xpm-stack-poss` − `xpm` | **+1.02 [+0.15, +1.97]** worse | +1.02 [+0.14, +1.88] worse | **+1.78 [+0.41, +3.16]** worse | +1.78 [+0.41, +3.24] worse |
| `xpm-overlap-off` − `xpm` | +0.00 [+0.00, +0.00] inconclusive | +0.00 [+0.00, +0.00] inconclusive | +0.00 [+0.00, +0.00] inconclusive | +0.00 [+0.00, +0.00] inconclusive |
| `xpm-overlap-cos` − `xpm` | -0.07 [-0.55, +0.43] inconclusive | -0.07 [-0.59, +0.49] inconclusive | **-0.84 [-1.52, -0.18]** better | -0.84 [-1.37, -0.36] better |
| `xpm-b2b-refit` − `xpm` | -0.16 [-0.37, +0.05] inconclusive | -0.16 [-0.38, +0.05] inconclusive | +0.06 [-0.25, +0.38] inconclusive | +0.06 [-0.24, +0.35] inconclusive |
| `xpm-b2b-off` − `xpm` | **+1.80 [+0.79, +2.83]** worse | +1.80 [+0.80, +2.90] worse | +0.73 [-0.84, +2.29] inconclusive | +0.73 [-0.67, +2.19] inconclusive |
| `xpm` − `hca` | **-53.78 [-61.80, -46.13]** better | -53.78 [-61.92, -45.51] better | **-60.57 [-72.45, -48.15]** better | -60.57 [-78.27, -43.04] better |
| `xpm` − `team_daily` | **-4.77 [-8.14, -1.48]** better | -4.77 [-8.21, -1.17] better | -2.15 [-6.87, +2.37] inconclusive | -2.15 [-6.46, +2.43] inconclusive |
| `xpm` − `ei_daily` | **-4.63 [-7.44, -1.99]** better | -4.63 [-7.37, -1.74] better | **-8.27 [-12.24, -4.23]** better | -8.27 [-12.32, -3.89] better |
| `xpm` − `darko_dpm` | **-3.92 [-6.77, -1.13]** better | -3.92 [-6.64, -1.08] better | **-7.56 [-11.86, -3.26]** better | -7.56 [-11.44, -3.36] better |
| `xpm` − `lebron` | **-3.75 [-6.67, -0.87]** better | -3.75 [-6.61, -1.02] better | **-5.95 [-10.58, -1.66]** better | -5.95 [-11.19, -0.82] better |
| `xpm` − `openrapm` | -2.48 [-5.34, +0.26] inconclusive | -2.48 [-5.02, +0.07] inconclusive | +1.06 [-4.45, +6.46] inconclusive | +1.06 [-5.12, +6.58] inconclusive |
| `xpm` − `bpm_bpm2` | -1.65 [-4.93, +1.61] inconclusive | -1.65 [-5.26, +1.92] inconclusive | -0.86 [-5.59, +3.71] inconclusive | -0.86 [-5.55, +3.85] inconclusive |
| `xpm` − `pipm_classic` | **-12.41 [-16.42, -8.49]** better | -12.41 [-17.62, -7.77] better | **-15.33 [-21.72, -9.59]** better | -15.33 [-23.45, -7.97] better |

RMSE and log-loss deltas with their intervals are in the JSON (`native.results.<cohort>.game.paired`).

## Shared M11 views

`m11_run.run` on the same snapshots: shared context head plus mean-centered ratings, matched daily margin heads fit on 2021–23 with minutes and pace fixed. These views contain player ratings only, so they cannot test overlap or B2B. `xpm*` unrated minutes carry −2 here.

### Possession MSE, context-matched view, `xpm` minus reference

| Reference | Gold | Silver |
| --- | --- | --- |
| `hca` | **-38.19 [-42.06, -34.49]** better | **-38.74 [-43.91, -33.72]** better |
| `team_daily` | **-22.18 [-25.26, -18.84]** better | **-21.00 [-24.79, -17.17]** better |
| `ei_daily` | **-3.83 [-5.46, -2.16]** better | **-2.52 [-4.99, -0.22]** better |
| `darko_dpm` | **-12.04 [-14.63, -9.54]** better | **-7.66 [-11.43, -3.72]** better |

| Model | Gold matched | Gold free | Silver matched | Silver free |
| --- | --- | --- | --- | --- |
| `xpm-stack-poss` | 14,254.43 | 14,291.49 | 14,280.15 | 14,318.16 |
| `xpm-prior-box` | 14,255.21 | 14,290.86 | 14,282.69 | 14,319.69 |
| `xpm-w2-0` | 14,255.42 | 14,291.47 | 14,282.66 | 14,320.03 |
| `xpm` | 14,255.46 | 14,291.33 | 14,282.83 | 14,320.01 |
| `xpm-ctx-base` | 14,255.63 | 14,291.57 | 14,282.85 | 14,320.04 |
| `xpm-w2-50` | 14,256.17 | 14,291.82 | 14,283.69 | 14,320.62 |
| `xpm-raw` | 14,257.77 | 14,293.85 | 14,283.66 | 14,320.90 |
| `ei_daily` | 14,259.29 | 14,296.38 | 14,285.35 | 14,324.20 |
| `xpm-static` | 14,262.35 | 14,298.21 | 14,291.26 | 14,327.83 |
| `lebron` | 14,263.13 | 14,303.28 | 14,286.07 | 14,328.08 |
| `darko_dpm` | 14,267.50 | 14,309.92 | 14,290.49 | 14,334.02 |
| `openrapm` | 14,274.46 | 14,315.11 | 14,293.43 | 14,336.26 |
| `team_daily` | 14,277.64 | 14,309.74 | 14,303.83 | 14,339.04 |
| `pipm_classic` | 14,283.42 | 14,327.01 | 14,299.29 | 14,343.24 |
| `bpm_bpm2` | 14,293.11 | 14,338.62 | 14,306.67 | 14,352.01 |
| `hca` | 14,293.65 | 14,322.41 | 14,321.57 | 14,352.93 |

### Rookie, low-minute, established and traded slices (shared matched view), `xpm` minus reference

| Slice | Reference | Gold | Silver |
| --- | --- | --- | --- |
| rookie | `hca` | **-42.1 [-46.9, -37.4]** better | **-41.9 [-48.3, -35.4]** better |
| rookie | `ei_daily` | **-4.0 [-6.3, -1.7]** better | -2.7 [-6.0, +0.6] inconclusive |
| rookie | `darko_dpm` | **-11.6 [-14.9, -8.2]** better | **-5.4 [-10.3, -0.5]** better |
| low_minute | `hca` | **-36.2 [-40.6, -31.7]** better | **-40.3 [-46.1, -34.8]** better |
| low_minute | `ei_daily` | **-2.8 [-5.0, -0.7]** better | **-3.1 [-6.0, -0.2]** better |
| low_minute | `darko_dpm` | **-12.1 [-15.4, -8.9]** better | **-7.8 [-12.1, -3.7]** better |
| established | `hca` | **-33.2 [-39.1, -27.7]** better | **-33.9 [-41.9, -26.3]** better |
| established | `ei_daily` | **-3.7 [-6.1, -1.3]** better | -2.3 [-5.6, +1.0] inconclusive |
| established | `darko_dpm` | **-12.6 [-16.6, -8.5]** better | **-11.2 [-17.4, -5.2]** better |
| traded | `hca` | **-42.7 [-49.7, -36.1]** better | **-47.1 [-56.9, -37.3]** better |
| traded | `ei_daily` | **-3.7 [-6.7, -0.9]** better | **-6.1 [-11.3, -0.8]** better |
| traded | `darko_dpm` | **-13.1 [-17.6, -8.7]** better | -4.7 [-12.7, +3.4] inconclusive |

### Game views, margin RMSE and `xpm` minus reference

RMSE deltas in points with game-clustered 95% intervals. The shared views use the harness heads, not `xpm`'s native heads.

| View | Cohort | `xpm` RMSE | `darko_dpm` RMSE | `ei_daily` RMSE | `team_daily` RMSE | `hca` RMSE | `xpm` − `darko_dpm` | `xpm` − `ei_daily` | `xpm` − `team_daily` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| projected | Gold | 13.987 | 14.061 | 14.086 | 14.091 | 15.735 | -0.074 [-0.164, +0.021] | -0.099 [-0.187, -0.015] | -0.104 [-0.220, +0.014] |
| projected | Silver | 14.501 | 14.729 | 14.753 | 14.544 | 16.430 | -0.228 [-0.365, -0.094] | -0.252 [-0.382, -0.130] | -0.043 [-0.192, +0.103] |
| actual | Gold | 13.878 | 13.895 | 14.006 | 14.091 | 15.735 | -0.016 [-0.113, +0.087] | -0.127 [-0.222, -0.032] | -0.213 [-0.346, -0.077] |
| actual | Silver | 14.294 | 14.450 | 14.579 | 14.544 | 16.430 | -0.156 [-0.304, -0.019] | -0.285 [-0.422, -0.152] | -0.250 [-0.449, -0.065] |
| actual_established | Gold | 13.935 | 14.022 | 14.080 | 14.091 | 15.735 | -0.086 [-0.181, +0.017] | -0.145 [-0.243, -0.047] | -0.156 [-0.291, -0.013] |
| actual_established | Silver | 14.348 | 14.469 | 14.592 | 14.544 | 16.430 | -0.121 [-0.270, +0.029] | -0.244 [-0.380, -0.119] | -0.196 [-0.425, +0.014] |

### Playoffs (held regular-season checkpoint)

Context-matched possession MSE, `xpm` minus reference. Playoff game-view results are in the JSON (`shared.cohorts.<cohort>_playoffs.games`). Playoff samples are small and every interval is wide; none of this decides anything.

| Cohort | `xpm` − `hca` possession | `xpm` − `team_daily` possession | `xpm` − `ei_daily` possession | `xpm` − `darko_dpm` possession |
| --- | --- | --- | --- | --- |
| Gold playoffs | -5.6 [-24.6, +11.9] inconclusive | +3.6 [-12.5, +19.8] inconclusive | **-6.1 [-12.5, -0.2]** better | **-46.5 [-57.3, -35.2]** better |
| Silver playoffs | -1.6 [-23.0, +21.1] inconclusive | **+18.9 [+2.1, +36.2]** worse | **-19.0 [-27.0, -11.4]** better | **-50.2 [-64.2, -36.0]** better |

## Year-to-year stability and next-season RAPM

Both come from the M11 shared scorer on end-of-regular-season snapshots. Year-to-year is the Pearson correlation of total rating between consecutive seasons on the players rated in both; next-season RAPM is the correlation of total rating with the #28 independent RAPM of the following season (≥ 250 possessions per role) on the players in common. These are descriptive; they do not decide.

| Model | Year-to-year 2023→24 | Year-to-year 2024→25 | Next-season RAPM, 2023 | Next-season RAPM, 2024 |
| --- | --- | --- | --- | --- |
| `xpm` | 0.846 | 0.856 | 0.451 | 0.482 |
| `xpm-w2-0` | 0.850 | 0.859 | 0.447 | 0.477 |
| `xpm-w2-50` | 0.845 | 0.854 | 0.452 | 0.482 |
| `xpm-raw` | 0.849 | 0.855 | 0.429 | 0.460 |
| `xpm-ctx-base` | 0.843 | 0.853 | 0.450 | 0.483 |
| `xpm-prior-box` | 0.851 | 0.860 | 0.456 | 0.483 |
| `xpm-stack-poss` | 0.891 | 0.895 | 0.453 | 0.474 |
| `xpm-static` | 0.817 | 0.824 | 0.342 | 0.415 |
| `lebron` | 0.889 | 0.881 | 0.411 | 0.446 |
| `darko_dpm` | 0.927 | 0.911 | 0.445 | 0.422 |
| `ei_daily` | 0.818 | 0.768 | 0.423 | 0.422 |
| `openrapm` | 0.718 | 0.676 | 0.416 | 0.405 |
| `bpm_bpm2` | 0.820 | 0.810 | 0.396 | 0.374 |
| `pipm_classic` | 0.835 | 0.816 | 0.461 | 0.466 |

Player counts for year-to-year 2023→24 and 2024→25: `xpm` 583 and 576; `xpm-w2-0` 583 and 576; `xpm-w2-50` 583 and 576; `xpm-raw` 583 and 576; `xpm-ctx-base` 583 and 576; `xpm-prior-box` 583 and 576; `xpm-stack-poss` 583 and 576; `xpm-static` 584 and 579; `lebron` 2,051 and 2,154; `darko_dpm` 1,071 and 1,174; `ei_daily` 600 and 636; `openrapm` 583 and 577; `bpm_bpm2` 583 and 577; `pipm_classic` 583 and 577.

Players in common (xpm): year-to-year 583 and 576; next-season RAPM 414 and 415. Offense and defense correlations are in the JSON. Player sets differ by model (each correlation uses the players that model rates in both seasons; counts above), so cross-model year-to-year comparisons are only indicative, and no common-set recomputation was done (it would be a new post-freeze analysis). `xpm` has lower year-to-year correlations than `darko_dpm` and `lebron` on those sets, and `static` (season-ahead only) predicts next-season RAPM worse than the in-season arms in both years.

## Frozen parameters and the overlap and B2B layer

Selected before 2023-07-01: RAPM half-life 730 days, offense ridge 2,000, defense ridge 1,000; prior α 1 (offense) and 100 (defense). The 2022 parent drives every 2023+ output. The ridge on the in-season stack leaves the 2022 parent's weights, h and b̂ unchanged, so the unregularized and regularized final weights coincide (both are in the freeze record).

| Arm | γ (`overlap-load`) | unconstrained γ | γ′ (`overlap-cos`, ridge parents) | γ′ (plain parents) | b̂ in-season | b̂ season-ahead | h in-season |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `xpm` | 0.000 | -1.51 | 27.44 | 29.34 | -2.046 | -1.989 | 2.465 |
| `w2-0` | 0.000 | -1.49 | 25.82 | 27.23 | -2.041 | -1.991 | 2.465 |
| `w2-50` | 0.000 | -1.75 | 29.34 | 31.46 | -2.052 | -1.987 | 2.465 |
| `raw` | 0.000 | -1.61 | 20.70 | 21.06 | -2.040 | -1.988 | 2.457 |
| `ctx-base` | 0.000 | -1.46 | 27.68 | 29.57 | -2.047 | -1.989 | 2.465 |
| `prior-box` | 0.000 | -1.52 | 27.32 | 29.26 | -2.047 | -1.990 | 2.466 |
| `stack-poss` | 0.000 | -0.78 | 23.32 | 24.83 | see note | see note | see note |
| `static` | 0.000 | -4.46 | 40.25 | 40.25 | see note | -1.989 | see note |

`stack-poss` b̂ and h are in its `game_layer` block in the freeze record (its stack has no h or b̂ of its own). `static` has no in-season stack and uses `xpm`'s season-ahead parents, so its season-ahead b̂ is `xpm`'s. In-season final-parent weights for `xpm` (offense, defense): B90_D 0.100, B90_O 0.170, M60_D 0.263, M60_O 0.202, P_D 0.188, P_O 0.352, R_D 0.607, R_O 0.482.

The primary `overlap-load` penalty fit to γ = 0 in every arm (the unconstrained estimate is negative), so `xpm` and `overlap-off` are the same predictor and the `overlap-cos` arm carries the only overlap test.

## Luck drift, 2023–24 to 2025–26

League-mean adjusted minus actual points per 100 possessions, regular season, from `xpm-possessions-v2` (computed after the freeze). The #352 criterion is |drift| ≤ 0.2.

| Season | Possessions | `w0` | `w25` | `w50` | Exceeds 0.2 |
| --- | --- | --- | --- | --- | --- |
| 2023-24 | 210,324 | +0.105 | +0.041 | -0.023 | none |
| 2024-25 | 208,155 | -0.023 | -0.080 | -0.137 | none |
| 2025-26 | 210,318 | +0.035 | +0.004 | -0.028 | none |

## Architectural gaps against xpmhoops.com

Every **Original** or **Inferred** point in BIL's xPM reference where the published description is silent or ambiguous. X1 is the [method page](https://xpmhoops.com/method/) and X2 the [live-test protocol](https://xpmhoops.com/live/protocol.html), both as read on 2026-12-07 ([specification §1](xpm-methodology.md#1-sources)). Sources: [xpm-methodology.md](xpm-methodology.md), [xpm-possessions.md](xpm-possessions.md), [xpm-features.md](xpm-features.md), [xpm-stack.md](xpm-stack.md). No gap was closed by looking at published xPM values.

| Area | X1 / X2 says | BIL does | Label |
| --- | --- | --- | --- |
| Possession panel | 7.6 million possession segments with all ten players on the floor, 2000-01 to 2025-26 | Canonical model rows (2004-05 onward, registered cohort, no rows for four seasons). Rows with mid-possession substitutions are absent, not split into segments. About 1% of games unparsed in X1; BIL drops whatever the canonical build drops | Original (panel); Inferred (segments split at substitutions) |
| Luck adjustment scope | Each made free throw and three, and a quarter of each two, replaced by the shooter's expected make | Every attempt (made or missed) is replaced, so the form is points + Σ(p̂ − made); misses are owned by the unique same-team possession containing the event; technical and flagrant free throws and team heaves are not adjusted; offensive rebounds and later points are not adjusted | Inferred; Original (ownership) |
| Shooter p̂ | Expected make of the shooter; model not published | As-of padded shooter rates (S7 constants, X_2P = 127.33), prior-season box-log prior, strictly before the possession's date, plus an as-of league recentering by shot class with a 500-attempt minimum. The recentering was added after v1's drift failed, before any 2023+ outcome | Original |
| Opponent shooting | "Opponents' hot or cold shooting stops being charged to defenders" | The defense uses the opposing shooters' p̂, with no team-opponent rate | Inferred |
| Game-state controls | Controls for score margin, late-game margin, garbage time and end-of-game fouling | Home, clipped margin, margin × late, period and clock flags, a garbage flag (period ≥ 4, absolute margin ≥ 20) and a pre-possession foul-state flag (period ≥ 4, ≤ 60 s, offense up 1 to 10). Entered as unpenalized covariates, not as weights | Original (definitions); Inferred (controls, not weights) |
| Ridge form and time decay | A time-decayed ridge regression on every possession | One-pass coordinate search over half-life {90, 180, 365, 730} days and λ_O, λ_D on pre-2023 blocks; the selected values are 730 days, 2,000 and 1,000. Separate offense and defense columns with two penalties | Original hyperparameters; Inferred form |
| Month intercepts | Not mentioned | One unpenalized intercept per season, calendar month and regular or playoff status, to absorb the luck target's within-season drift | Original (added after #352's drift finding) |
| Twenty box-score rates | "Twenty box-score rates" are not listed | 13 box-v1 rates plus seven new ones (points, 3PA, usage, TS%, FTA rate, minutes per game, starts share), padded with S7 constants | Original |
| Demographic prior and aging | Age, height, draft slot and experience set the starting estimate and aging path; harder on players past 34 | Two dated ridge mappings (`prior-ahead`, `box-now`) on #28 independent RAPM labels, with age, age², an age-34 hinge, height, draft slot and experience; α chosen on 2021–23 folds. Draft slots from SportsDataverse history with `known_as_of` dating. Birth dates and roster `exp` fields were recorded later than the dates they describe | Original; Inferred (hinge) |
| How the prior enters | Not stated | As stack inputs (P, B90), not as a ridge prior on the RAPM | Inferred |
| In-season refresh windows | Ratings refresh every morning from the in-season model; detail is a runtime value | R refit weekly in tuning seasons; B90 (90-day box) and M60 (60-day zero-prior ridge) recomputed daily in evaluation seasons but, in the #354 build, carried from the latest cutoff snapshot after #353's daily cutoffs end (about 168 days into a season), so late-season days use a snapshot a few days old | Original (windows from #350); Original (stale snapshots) |
| Stack form | "Every weight is fit to predict the next season's game margins from earlier seasons only, with players weighted by expected minutes" | Nonnegative per-side weights on P, R, B90, M60 (R, P for season-ahead), fit by NNLS jointly with h and b̂ on pre-2023 games, with #39 projected minutes and box-log Npos. A preregistered ridge toward the 2022–23 parent was applied to the in-season stack after it tripped the stability rule | Inferred form; Original details |
| Npos | X2: per-possession margin using the game's possessions | Box-log mean possessions for every season, not canonical-row counts (which are 0.85 to 0.86 of box possessions) | Original (amended in #354) |
| Centering | Possession-weighted average player is 0 on offense and on defense, per season | Each component is centered per side with this season's possessions before the cutoff, last season's on opening day, applied at every as-of day | Original (as-of rule) |
| Team rating and replacement | Σ XPM·minutes/48 with end-of-bench players at −2 per 100 | −2 per 100 for any projected minutes held by a player without a rating, which is wider than X1's use | Original |
| Minutes | Expected minutes; listed-out players' minutes redistributed (caps 6 and 38) using the injury list | #39 projected minutes (mean of the last 10 team games). The injury-list redistribution is not built: no historical pregame availability exists | Original reuse; Documented, not built |
| Overlap penalty | "A small penalty for lineups whose players overlap in what they do"; form and size unpublished | `overlap-load` on usage, assist and rebound load above a league-typical team; `overlap-cos` experimental. γ fit by constrained least squares on pre-2023 residuals; it fit to 0 for `overlap-load` | Original |
| Back-to-back | X2: −1.70 per 100, fit on 2016-17 to 2025-26 | −1.70 in the forecast layer of `xpm` only; b̂ from pre-2023 games (about −2.05 in-season, −1.99 season-ahead) for every fit and the margin head. The constant overlaps the evaluation seasons | Documented constant; Original use |
| Home edge and margin mapping | X1's game-odds mixture with a team "margin rating" Kalman filter, pace, home edge and spread are runtime values | Not built. M11's margin head (OLS with Gaussian scale on 2021–23 games) supplies the home edge and win probability; h from the stack parent is added to the signal. `team_daily` stands in as the team-only comparator | Original (mapping); out of scope (mixture) |
| Expected-share rule | X2: mean possession share over a player's previous 10 games | #39 minute shares; no same-day appearances | Original reuse |
| Uncertainty, simulators, trade machine, schedule table, starting-five diagnostics, playoff re-rating, career projections | Published features | Not built | Out of scope |
| Published values | XPM publishes ratings, forecasts and downloads | Never used for fitting, selection, tuning or arm choice (ADR-0056). The optional post-freeze aggregate diagnostic was not run | Policy |
| Selection seasons | X1 chose settings on 2013-14 to 2016-17 and tests 2017-18 onward | BIL selects on its own pre-2023 folds; X1's settings are unknown | Unknown / Original |
| Which quantities are future-tuned | "Every weight" is fit to predict future margins (§5 item 7) | Only the stack weights, γ, γ′, h and b̂ are tuned on future margins. λ, half-life and the box coefficients are tuned on possession MSE or label folds, not future margins | Original (§5 item 7) |
| Historical restatement | Whether xPM's historical ratings were restated by later model versions (§5 item 12) | Unknown. BIL's ratings are strict as-of and never restated | Unknown |
| Game to cutoff, ratings schedule and season-ahead centering | n/a | A game is rated at the latest cutoff at or before its date (weekly through 2022-23, daily after); seasons without in-season components get weekly snapshots; season-ahead ratings are re-centered per cutoff using box-log weights when the previous season has no canonical rows (#354 Original decisions 5, 12 and 16). Known limitation: in the box-only seasons 2011-12, 2013-14 and 2017-18 the fallback is centered on the previous season's canonical weights, offsetting means by up to about -0.17 per 100 (pre-2023 output only) | Original |
| #355 shared-view replacement and heads | n/a | The -2 game replacement in the shared views is a wrapper of the canonical loader, and the native game head is fit per scored layer on the b-hat layer (see the decisions above) | Original |
| Sub-form sensitivities | n/a | `gt-weight` (garbage down-weighting) and `foul-wide` (wider foul window) were registered but not run | Original (omitted) |

## Pre-freeze deviation and post-freeze errata

- **Pre-freeze deviation from the preregistration.** Specification §7 registers `gt-weight` and `foul-wide` as sensitivities. They were dropped before the freeze for the reasons in [Not done](#not-done), which removes two registered sensitivities. §7.1 of the specification lists the omission among decisions that "fill gaps" and says they add no new arm; that wording is inaccurate. It is a deviation, not a gap fill, and the specification is left unedited because the freeze hashes it. Building them later needs a new issue and a v2 freeze.
- **Erratum, `validation.py` docstring.** The module docstring (lines 17-18) says `dry` "never loads a 2023+ outcome". It loads the box and game logs for all seasons through the harness loader but scores nothing dated 2023-07-01 or later; it should read "never scores". The file is hashed by the freeze, so the text is left unchanged.

## Not done

- **`gt-weight` and `foul-wide`.** Both are registered sensitivities that substitute fresh RAPM and M60 fits into `xpm`'s frozen stack. #353 built neither arm (each RAPM arm took about 25 minutes of ridge fits on the full schedule, plus rolling M60 fits), and the #354 driver has no fixed-weight substitution mode. Building them needs new fits, a new build directory and a substitution driver, so the freeze records them as omitted. They are reported here as not run, with no result.
- **Optional external diagnostic** against published XPM ratings: not run (specification §6).
- **Wrapper, not harness change.** The −2 shared-view replacement is a wrapper of `m11_inputs.canonical_parquet` inside the xPM module. `bil.evaluation` is unchanged. The BPM and PIPM comparators in the shared views keep the canonical default 0 for unrated minutes (as in their own validations), and in the native game view they use the same default.
- **A native playoff game view and `xpm` overlap/B2B in playoffs** were not scored; the playoff rows above are the harness's shared views only.
- **Scored but not decisive.** Days 0–14 and after day 14 possession splits, week-clustered intervals, Silver, playoffs and the shared views decide nothing; the decision metrics are overall Gold possession MSE and overall Gold projected-minutes margin MSE.

## Reproduction

```sh
python -m bil.models.xpm.validation freeze --data data
# commit the freeze record, then:
python -m bil.models.xpm.validation score  --data data --output data/processed/xpm-validation-v1/native
python -m bil.models.xpm.validation shared --data data --exports data/processed/xpm-validation-v1/native --output data/processed/xpm-validation-v1/shared
python -m bil.models.xpm.report --output docs/research/xpm-validation-v1.json
python scripts/gen_xpm_validation_doc.py   # writes docs/research/xpm-validation.md from the JSON
```

`score` and `shared` refuse to run unless the freeze record is committed and every hashed input and source file still matches it.
