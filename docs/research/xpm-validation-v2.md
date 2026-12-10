# xPM v2 validation on the M11 harness (#428)

This document reruns the [#355 validation](xpm-validation.md) on the corrected v2 pipeline: #425 features, #426 stack and #427 possession recentering. The freeze record is [xpm-freeze-v2.json](xpm-freeze-v2.json). It was committed at `ccba48f` before any v2 outcome dated 2023-07-01 or later was scored. That commit is on branch `claude/issue-428-xpm-v2-validation`, not on `main`; `main` has the squash merge `4278667` (see Provenance). The run used `ccba48f`'s source tree and freeze hash `74b44dbe…`. The machine-readable results are in [xpm-validation-v2.json](xpm-validation-v2.json), which `bil.models.xpm.report` builds from the private run outputs. The v1 record ([xpm-freeze-v1.json](xpm-freeze-v1.json), [xpm-validation-v1.json](xpm-validation-v1.json), [xpm-validation.md](xpm-validation.md)) is unchanged. The same report code, given `--freeze docs/research/xpm-freeze-v1.json --run <v1 run>`, still reproduces the committed v1 aggregate byte for byte, apart from three new keys.

**Evidence class.** Every result is **Experimental**, and the v2 labels are stricter than v1's ([ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427)):
- **v2 is not a fresh holdout.** The #425–#427 amendments were designed after v1 had been scored on 2023–26. Each one corrects a defect found in pre-2023 code or artifacts. Each replacement rule was a direct correction or was chosen on development seasons only, but the authors had seen v1's 2023+ results.
- **Cohort labels.** Gold 2023–25 is *previously inspected* and Silver 2025–26 is *development-exposed* for every v2 comparison.
- **What v2 can and cannot show.** These results describe the corrected implementation. They are not a confirmation of xPM on unseen data.
- **Inherited labels.** Every label in [xpm-validation.md](xpm-validation.md#xpm-validation-on-the-m11-harness-355) still applies: γ, γ′ and the native heads carry the development-period label, and the forecast-layer B2B −1.70 carries the overlapping-external-constant label.
- **Sources.** No EPM, published xPM or other published output was used.

## What changed between v1 and v2

| Component | v1 (`xpm-freeze-v1`) | v2 (`xpm-freeze-v2`) |
| --- | --- | --- |
| Possession targets | `xpm-possessions-v2`: cumulative p̂ recentering (double-counted league drift) | `xpm-possessions-v3`: trailing 30-day recentering (#427) |
| RAPM | `xpm-rapm-v2` | `xpm-rapm-v3`, re-selected on v3 targets with the same development procedure. It again selects h = 730, λ_O = 2,000, λ_D = 1,000. |
| Prior | `xpm-prior-v3`; box α 1 (offense) and 100 (defense) | `xpm-prior-v4` (#425 imputation fix); the same development folds select α = 1 for every mapping. The grid is flat. |
| Rolling | `xpm-rolling-v2` | `xpm-rolling-v4`. The schedule now runs to the last regular-season date. The universe now keeps any player with box minutes in the previous 1,825 days (851,216 vs 536,927 scored native rows). |
| Stack | `xpm-stack-v2`; stability ridge anchored non-causally; in-season κ = 100 | `xpm-stack-v4`. The ridge is anchored on the parent dated *t*−1, and the RateBook weights follow the league reference (#426). The in-season κ for `xpm` is 10. |
| Arms | 8 (`gt-weight`, `foul-wide` omitted) | 10. `gt-weight` and `foul-wide` run as frozen-stack substitutions (§7.2). |
| Game diagnostic | none | B2B-matched comparator pairs (§7.2) |

Design, scored possessions and games, the bootstrap (game-clustered, 2,000 resamples, seed 2023) and the decision rule are identical to v1. In Gold, 418,479 possessions are scored in 2,423 games (2,455 game keys). In Silver, 210,318 possessions are scored in 1,221 games (1,225 game keys).

## Decision summary (Gold decides; Silver reported alongside)

Every delta is *arm minus `xpm`*, so a negative delta favours the arm. Possession deltas are native possession MSE (points² per 100 possessions). Game deltas are native projected-minutes margin MSE (points² per game). Each delta has a game-clustered 95% interval, and bold marks an interval that excludes 0. An `xpm` mechanism counts as a gain only when the ablation arm is **worse** in Gold. The v1 column repeats [xpm-validation.md](xpm-validation.md#decision-summary-gold-decides-silver-reported-alongside).

| Mechanism | Arm | Metric | v1 Gold | **v2 Gold** | v2 Silver | v2 reading (Gold) |
| --- | --- | --- | --- | --- | --- | --- |
| 2PA luck 25% vs 0% | `w2-0` | possession | -0.22 [-0.54, +0.09] | -0.23 [-0.55, +0.08] | -0.22 [-0.65, +0.20] | no gain shown |
| 2PA luck 25% vs 50% | `w2-50` | possession | **+0.88** [+0.52, +1.26] | **+0.96** [+0.59, +1.35] | **+0.88** [+0.37, +1.42] | gain |
| Luck adjustment vs raw | `raw` | possession | **+2.00** [+0.93, +3.06] | **+1.99** [+0.92, +3.07] | +0.62 [-0.94, +2.27] | gain |
| Full game-state controls | `ctx-base` | possession | -0.06 [-0.15, +0.04] | -0.07 [-0.16, +0.03] | -0.06 [-0.18, +0.07] | no gain shown |
| Garbage-time 0.5 weight (sub-form) | `gt-weight` | possession | not run | +0.02 [-0.12, +0.16] | **+0.47** [+0.21, +0.72] | no difference shown |
| Wider foul state (sub-form) | `foul-wide` | possession | not run | **-0.05** [-0.07, -0.03] | **-0.04** [-0.07, -0.01] | **arm better** (sensitivity only) |
| Demographic, draft, height prior | `prior-box` | possession | -0.09 [-0.26, +0.08] | +0.03 [-0.13, +0.20] | -0.03 [-0.30, +0.23] | no gain shown |
| In-season refresh | `static` | possession | **+5.44** [+3.94, +6.91] | **+5.45** [+3.96, +6.92] | **+7.55** [+5.45, +9.70] | gain |
| Future-margin vs possession tuning | `stack-poss` | game | **+1.02** [+0.15, +1.97] | **+1.24** [+0.27, +2.26] | **+2.43** [+0.95, +3.95] | gain |
| Overlap penalty (load) | `overlap-off` | game | +0.00 (γ = 0) | +0.00 (γ = 0) | +0.00 | no gain: γ = 0 again |
| Overlap penalty (cosine, experimental) | `overlap-cos` | game | -0.07 [-0.55, +0.43] | -0.39 [-1.11, +0.37] | **-1.49** [-2.48, -0.46] | no gain shown |
| B2B −1.70 vs b̂ | `b2b-refit` | game | -0.16 [-0.37, +0.05] | -0.15 [-0.36, +0.05] | +0.06 [-0.25, +0.38] | no gain shown |
| B2B −1.70 vs off | `b2b-off` | game | **+1.80** [+0.79, +2.83] | **+1.80** [+0.79, +2.84] | +0.73 [-0.85, +2.30] | gain |

**Reading.** Each mechanism's Gold verdict on its decision metric is the same in v1 and v2. The #425–#427 corrections change no conclusion, and the point estimates move by less than 0.13 everywhere except `stack-poss` (+0.22) and `overlap-cos` (−0.31). `xpm`'s own Gold MSE is 14,287.96 against v1's 14,287.92 for possessions, and 193.87 against 193.79 for game margins. Most secondary readings from v1 persist, with one reversal. v1 found `ctx-base` **worse** on Gold game margin MSE (+0.13 [+0.00, +0.26]). In v2 it is inconclusive (+0.14 [-0.00, +0.27]); the interval only just reaches 0. The readings that persist: on possession MSE (its own objective), `stack-poss` is better than `xpm` (Gold -1.63 [-2.35, -0.89]). On Gold game margin MSE, `prior-box` (-0.56 [-0.88, -0.26]) and `w2-0` (-0.69 [-1.21, -0.18]) are better, which is not their decision metric.

## Null and negative mechanism results

Every result below is reported as it stands, and none of them changes the registered primary (project plan rule 3).

- **Overlap-load is still inert.** γ fit to 0 in every v2 arm; the unconstrained estimate is negative in all of them (`xpm` −1.94; v1 −1.51). Under the v2 pipeline, which includes the #426 RateBook correction alongside #425 and #427 (no isolated RateBook run exists), the unconstrained γ became more negative, not less, so the penalty was not revived. `xpm` and `overlap-off` are again the same predictor.
- **Overlap-cos is not a Gold gain.** γ′ rose from 27.44 to 33.93 for `xpm`. The arm is again inconclusive in Gold and better than `xpm` only in Silver, which is development-exposed. A Silver-only improvement for an experimental arm decides nothing.
- **Demographics.** The demographic, draft and height prior does not beat the box-only prior on Gold possession MSE. The v1 point estimate slightly favoured `prior-box`, and the v2 estimate slightly favours `xpm`, but both intervals straddle 0. `prior-box` is again better on Gold game margin MSE, which is a secondary reading.
- **gt-weight.** On Gold possession MSE it is indistinguishable from `xpm`. In Silver, the 0.5 garbage-time weight is **worse** (+0.47 [+0.21, +0.72]), so the primary `garbage` column holds up there. In the game view it is inconclusive in both cohorts (Gold +0.08 [-0.11, +0.29]).
- **foul-wide is better than `xpm`.** This is the one sub-form sensitivity whose interval excludes 0 in Gold (-0.047 [-0.065, -0.027]) and Silver (-0.039 [-0.068, -0.011]). The effect is small: 0.05 points² against an MSE of about 14,288. It is inconclusive on game margin MSE (Gold -0.004 [-0.024, +0.015]). Under §7 the sub-form arms are sensitivities that never replace the primary, and Gold is previously inspected, so this is a candidate for a future development-period study, not a change to `xpm`. That study (#456, [xpm-foul-wide-dev.md](xpm-foul-wide-dev.md)) found `foul-wide` worse on the pre-declared development criterion (+0.31 [+0.08, +0.51]). Most of that comes from the RAPM context head, which is collinear with `final_two_minutes` and never enters xPM's ratings (#463). Scored on intercept + lineup only, the development comparison is inconclusive (+0.015 [−0.018, +0.055]), so `foul_state` stays as the registered primary, not because `foul-wide` hurt the ratings.
- **Luck drift.** Measured on `xpm-possessions-v3`, |drift| is at most 0.104 per 100 at `w25` (2025-26), and no season or weight exceeds 0.2 (table below).

## B2B-matched diagnostic (native game view, diagnostic only)

v1's native external claim compared `xpm`, which has a back-to-back term, with comparators that have none. §7.2 adds three matched sets of pairs, and all three are shown. The cleanest pair is `xpm-b2b-refit` against `<comparator>+b2b`, because both sides carry the same pre-2023 b̂ schedule term and each has a head refit on 2021–23. Each delta is model minus comparator margin MSE.

| Comparator | v1 `xpm` vs comparator, Gold | v2 `xpm` vs comparator, Gold | v2 `xpm-b2b-off` vs comparator, Gold | v2 `xpm` vs comparator+b2b, Gold | **v2 `xpm-b2b-refit` vs comparator+b2b, Gold** | v2 refit vs +b2b, Silver |
| --- | --- | --- | --- | --- | --- | --- |
| `darko_dpm` | **-3.92** [-6.77, -1.13] | **-3.84** [-6.77, -1.00] | -2.04 [-4.81, +0.65] | -1.81 [-4.48, +0.83] | -1.97 [-4.67, +0.71] | **-6.12** [-10.14, -2.03] |
| `ei_daily` | **-4.63** [-7.44, -1.99] | **-4.55** [-7.42, -1.80] | **-2.75** [-5.38, -0.20] | -2.48 [-5.11, +0.00] | **-2.64** [-5.28, -0.16] | **-6.91** [-10.61, -3.22] |
| `lebron` | **-3.75** [-6.67, -0.87] | **-3.68** [-6.62, -0.76] | -1.87 [-4.73, +0.89] | -1.68 [-4.49, +1.03] | -1.83 [-4.66, +0.91] | **-4.58** [-9.06, -0.49] |
| `openrapm` | -2.48 [-5.34, +0.26] | -2.40 [-5.32, +0.35] | -0.59 [-3.28, +1.94] | -0.26 [-2.94, +2.27] | -0.41 [-3.07, +2.09] | +2.04 [-3.34, +7.38] |
| `bpm_bpm2` | -1.65 [-4.93, +1.61] | -1.57 [-4.89, +1.68] | +0.23 [-2.98, +3.52] | +0.21 [-2.95, +3.45] | +0.06 [-3.13, +3.32] | +0.49 [-3.96, +4.77] |
| `pipm_classic` | **-12.41** [-16.42, -8.49] | **-12.33** [-16.47, -8.37] | **-10.53** [-14.48, -6.57] | **-10.79** [-14.64, -6.84] | **-10.94** [-14.83, -6.97] | **-14.03** [-20.39, -8.17] |

**Reading.** Adding the same B2B term to a comparator cuts its Gold margin MSE by 1.5 to 2.1 points² (for example `darko_dpm` 197.71 → 195.69 and `lebron` 197.55 → 195.55). That removes about half of `xpm`'s native Gold lead over `darko_dpm` and `lebron`. The share differs for the other comparators: about 11% for `pipm_classic` and most or all of the lead for `openrapm` and `bpm_bpm2`. **With B2B matched, `xpm`'s Gold advantage over `darko_dpm` and `lebron` is not significant in any of the three registered matched sets.**
- **`pipm_classic`.** The advantage stays significant in all three sets.
- **`ei_daily`.** It stays significant in two sets (`b2b-off` and `b2b-refit`), but not in `xpm` vs `ei_daily+b2b`, whose upper bound is +0.004.
- **Silver.** Under the cleanest matching it still holds against `darko_dpm`, `ei_daily` and `lebron`.
- **`bpm_bpm2` and `openrapm`.** The advantage was never significant.

About half of the v1 claim that xPM beats DARKO in the native Gold game view is therefore a schedule-layer effect, and what remains is not significant.

**Caveat: the `+b2b` comparators were attenuated (#464, disclosed after scoring).** Each `<comparator>+b2b` head was one OLS slope fit on the sum raw + B2B. That multiplied the B2B term by the comparator's rating-scale slope, so the comparators did not get the same B2B adjustment.

Slopes measured on the 2021–23 development games only (2,460 games, the `xpm-stack-v4` forecast table):

| Model | Single slope | B2B relative to `xpm-b2b-refit` |
| --- | --- | --- |
| `xpm-b2b-refit` | 1.095 | baseline |
| `openrapm` | 1.098 | 0% |
| `ei_daily` | 0.972 | −11% |
| `lebron` | 0.942 | −14% |
| `darko_dpm` | 0.881 | −20% |
| `bpm_bpm2` | 0.732 | −33% |
| `pipm_classic` | 0.534 | −51% |

The "+b2b" and "b2b-refit" columns above therefore still give `xpm` a stronger effective B2B adjustment than `darko_dpm`, `bpm_bpm2` and `pipm_classic` (Inferred: this favors `xpm` in those pairs). The Gold and Silver deltas are not rescored here, because that would read 2023+ outcomes outside a freeze. The table stands as frozen and scored, with this caveat.

From #464, the code adds the B2B term as a fixed offset after each model's own head (`validation.b2b_head` and `calibrate_b2b`: a + b·raw + B, with a and b fit by OLS of margin − B on raw), so B enters every model with coefficient 1. The matched xPM model is `xpm-b2b-matched`, xPM's B2B-free layer under the same rule, scored against each `<comparator>+b2b` in place of `xpm-b2b-refit`. This applies to the next freeze version and to M11's final comparison (#349).

## Year-to-year stability and next-season RAPM (secondary, descriptive)

These were in [xpm-validation-v2.json](xpm-validation-v2.json) but missing from this page (#465). Definitions are as in [v1](xpm-validation.md#year-to-year-stability-and-next-season-rapm):
- **Year-to-year:** the Pearson correlation of end-of-regular-season total rating between consecutive seasons, on the players the model rates in both.
- **Next-season RAPM:** the correlation of total rating with the following season's #28 independent RAPM (≥ 250 possessions per role).

v1 values are in parentheses where v1 scored the model. They decide nothing.

| Model | Year-to-year 2023→24 | Year-to-year 2024→25 | Players, 2023→24 / 2024→25 | Next-season RAPM, 2023 | Next-season RAPM, 2024 |
| --- | --- | --- | --- | --- | --- |
| `xpm` | 0.845 (0.846) | 0.857 (0.856) | 926 / 971 (583 / 576) | 0.446 (0.451) | 0.480 (0.482) |
| `xpm-ctx-base` | 0.843 (0.843) | 0.855 (0.853) | 926 / 971 (583 / 576) | 0.445 (0.450) | 0.481 (0.483) |
| `xpm-foul-wide` | 0.845 | 0.857 | 926 / 971 | 0.446 | 0.480 |
| `xpm-gt-weight` | 0.846 | 0.859 | 926 / 971 | 0.449 | 0.475 |
| `xpm-prior-box` | 0.850 (0.851) | 0.860 (0.860) | 926 / 971 (583 / 576) | 0.453 (0.456) | 0.481 (0.483) |
| `xpm-raw` | 0.855 (0.849) | 0.861 (0.855) | 926 / 971 (583 / 576) | 0.431 (0.429) | 0.456 (0.460) |
| `xpm-stack-poss` | 0.889 (0.891) | 0.893 (0.895) | 926 / 971 (583 / 576) | 0.449 (0.453) | 0.477 (0.474) |
| `xpm-static` | 0.817 (0.817) | 0.819 (0.824) | 584 / 579 | 0.339 (0.342) | 0.415 (0.415) |
| `xpm-w2-0` | 0.854 (0.850) | 0.863 (0.859) | 926 / 971 (583 / 576) | 0.444 (0.447) | 0.475 (0.477) |
| `xpm-w2-50` | 0.843 (0.845) | 0.855 (0.854) | 926 / 971 (583 / 576) | 0.445 (0.452) | 0.482 (0.482) |
| `lebron` | 0.889 (0.889) | 0.881 (0.881) | 2,051 / 2,154 | 0.411 (0.411) | 0.446 (0.446) |
| `darko_dpm` | 0.927 (0.927) | 0.911 (0.911) | 1,071 / 1,174 | 0.445 (0.445) | 0.422 (0.422) |
| `ei_daily` | 0.818 (0.818) | 0.768 (0.768) | 600 / 636 | 0.423 (0.423) | 0.422 (0.422) |
| `openrapm` | 0.718 (0.718) | 0.676 (0.676) | 583 / 577 | 0.416 (0.416) | 0.405 (0.405) |
| `bpm_bpm2` | 0.820 (0.820) | 0.810 (0.810) | 583 / 577 | 0.396 (0.396) | 0.374 (0.374) |
| `pipm_classic` | 0.835 (0.835) | 0.816 (0.816) | 583 / 577 | 0.461 (0.461) | 0.466 (0.466) |

- **Player pools grew with the #425 universe.** Every in-season xPM arm's year-to-year pool rose by about 60–70%: 583 → 926 for 2023→24 and 576 → 971 for 2024→25. The rolling universe now keeps any player with box minutes in the previous 1,825 days, so inactive players stay rated (Inferred: most of the added pairs are players with few or no minutes). `xpm-static` (season-ahead only) keeps 584 and 579.
  - The correlations are therefore not on comparable sets, against v1 or across models.
  - `xpm`'s year-to-year correlation is essentially unchanged (0.845 against 0.846; 0.857 against 0.856), but over a broader and different population. No common-set recomputation was done, because it would be a new post-freeze analysis.
- **Next-season RAPM is on the same 414 and 415 players as v1.** `xpm` dipped slightly: 0.451 → 0.446 for 2023 and 0.482 → 0.480 for 2024. `xpm-raw` and `xpm-stack-poss` moved by similar small amounts in both directions. `static` again predicts next-season RAPM worst among the xPM arms.

## Shared M11 views (secondary)

v2 is scored on the current M11 harness, which adds a `context_calibrated` possession view (ADR-0058) that v1's harness did not have. The #425 universe adds about 46% more snapshot rows, mostly inactive players. M11 subtracts the unweighted snapshot mean, so the shared `context_matched` and `context_free` levels shift with these rows, and `context_calibrated` is the comparable shared possession view (freeze deviation, §7.2). Each delta is `xpm` minus reference possession MSE.

| Reference | v1 matched, Gold | v2 matched, Gold | **v2 calibrated, Gold** | v2 calibrated, Silver |
| --- | --- | --- | --- | --- |
| `hca` | **-38.19** [-42.06, -34.49] | **-37.87** [-41.79, -34.08] | **-36.49** [-39.85, -33.30] | **-33.22** [-37.92, -28.81] |
| `team_daily` | **-22.18** [-25.27, -18.84] | **-21.86** [-24.97, -18.49] | **-20.49** [-23.13, -17.89] | **-15.49** [-18.89, -12.04] |
| `ei_daily` | **-3.83** [-5.46, -2.16] | **-3.51** [-5.11, -1.84] | **-5.58** [-7.19, -3.77] | **-3.83** [-6.25, -1.60] |
| `darko_dpm` | **-12.04** [-14.63, -9.54] | **-11.72** [-14.19, -9.27] | +0.75 [-0.93, +2.44] | **+2.84** [+0.36, +5.22] (worse) |

**Reading.** Once each model's level and context are calibrated, `xpm` no longer beats `darko_dpm` on shared Gold possession MSE, and it is **worse** in Silver. The large matched-view lead over DARKO (v1 and v2) comes mostly from level and context, not from player ratings. `xpm` still beats `hca`, `team_daily` and `ei_daily` in the regular-season matched and calibrated views. The playoff rows are weaker; for example, Gold playoff calibrated `ei_daily` is +1.77, inconclusive. In the shared projected-minutes game view, which has no B2B term, `xpm` − `darko_dpm` margin RMSE is -0.071 [-0.164, +0.026] in Gold (v1 -0.074 [-0.164, +0.021]) and -0.218 [-0.359, -0.081] in Silver (v1 -0.228). Gold includes 0 and Silver is better. Playoff rows are in the JSON. As in v1, they decide nothing.

## Overall reading

- **Internal mechanisms.** Every v1 mechanism verdict on its decision metric reproduces under the corrected pipeline: luck at 25% and the adjustment itself, in-season refresh, future-margin tuning and the B2B layer. The overlap-load penalty is inert, and demographics and the full game-state controls show no Gold gain.
- **External claims.** Against DARKO, both external claims weaken once the comparison is matched:
  - In the native game view, the Gold advantage loses significance once the B2B schedule term is matched.
  - In the calibrated shared possession view, `xpm` is level with DARKO in Gold and worse in Silver.
  - `xpm` stays significantly ahead of `hca` and `team_daily` in the regular-season shared matched and calibrated views.
  - It stays significantly ahead of PIPM classic in every B2B-matched set.
  - It stays significantly ahead of BIL's EPM replication (`ei_daily`) in the calibrated shared view and in two of the three B2B-matched sets.
  - Every one of these readings carries the ADR-0061 labels. None is evidence about unseen seasons.

## Frozen parameters

| Arm | γ (load) | unconstrained γ | γ′ (cos) | in-season κ | v1 γ′ | v1 κ |
| --- | --- | --- | --- | --- | --- | --- |
| `xpm` | 0 | -1.94 | 33.93 | 10 | 27.44 | 100 |
| `w2-0` | 0 | -2.00 | 31.23 | 1 | 25.82 | 100 |
| `w2-50` | 0 | -2.08 | 36.43 | 10 | 29.34 | 100 |
| `raw` | 0 | -1.91 | 21.91 | 100 | 20.70 | 100 |
| `ctx-base` | 0 | -1.88 | 34.31 | 10 | 27.68 | 100 |
| `prior-box` | 0 | -2.17 | 33.16 | 1 | 27.32 | 100 |
| `stack-poss` | 0 | -0.97 | 21.20 | 0 | 23.32 | 100 |
| `static` | 0 | -4.30 | 56.16 | — | 40.25 | — |
| `gt-weight`, `foul-wide` | `xpm`'s (substitution) | | | | not run | |

With the causal *t*−1 anchor, the stability ridge selects κ between 0 and 100 by arm instead of v1's uniform κ = 100 (an artefact of the non-causal anchor, #426). The stability rule still flags the in-season stack (`stability_flagged`). That is reported here, and no parameter was retuned. Full weights, h and b̂ are in the JSON and the freeze record.

## Luck drift, 2023–24 to 2025–26 (`xpm-possessions-v3`)

| Season | Possessions | `w0` | `w25` | `w50` | Exceeds 0.2 |
| --- | --- | --- | --- | --- | --- |
| 2023-24 | 210,324 | -0.012 | -0.044 | -0.076 | none |
| 2024-25 | 208,155 | -0.008 | -0.040 | -0.071 | none |
| 2025-26 | 210,318 | -0.087 | -0.104 | -0.121 | none |

## Provenance and deviations

- **Commits.** The freeze and scoring ran at `ccba48f` (branch `claude/issue-428-xpm-v2-validation`; PR #453 was squash-merged as `4278667`, so `ccba48f` is not reachable from `main`). `xpm-rapm-v3` and `xpm-prior-v4` manifests record branch commits `97fa6e2` and `7e8ca61`. These reached `main` by squash merge, and their module hashes equal the frozen code (§7.2).
- **Known deviations.** All are recorded in the freeze record before scoring: ADR-0061 labels, the overlapping B2B constant, γ = 0, the universe's effect on the shared views, and the shared-view −2 wrapper for `xpm` arms against canonical 0 for BPM and PIPM.
- **Report code.** `bil.models.xpm.report` gained `--freeze`, `version`, `substitution_arms`, `b2b_matched` and the `context_calibrated` view after scoring. It is outside the frozen closure and adds no scoring of its own.
- **Not done.** The optional external diagnostic against published XPM ratings was not run (specification §6). There is still no native playoff game view.

## Reproduction

```sh
python -m bil.models.xpm.validation freeze --data data
# commit the freeze record, then:
python -m bil.models.xpm.validation score  --data data --output data/processed/xpm-validation-v2/native
python -m bil.models.xpm.validation shared --data data --exports data/processed/xpm-validation-v2/native --output data/processed/xpm-validation-v2/shared
python -m bil.models.xpm.report --run data/processed/xpm-validation-v2 --output docs/research/xpm-validation-v2.json
```

`score` and `shared` refuse to run unless the freeze record is committed and every hashed input and source file matches it. After the report change and this document were added (`77a1a8f`), `check_freeze` still returned `74b44dbe…`. **The freeze is historical at the merged HEAD.** ADR-0062 (#438) was appended to `docs/DECISIONS.md` after ADR-0061, so the ADR-0061 section that `adr_text` extracts now ends with one extra blank line. `check_freeze` therefore refuses on `inputs_sha256.adr_0061_text`. The ADR's wording is unchanged: the two texts are equal after `rstrip()`. **Replay (#465).** On `main`'s history the freeze commit is the squash merge `4278667`. Every `code_sha256` entry, every hashed research doc and the ADR-0056 text match the record there. `test_committed_v2_freeze_record_matches_the_squash_commit` checks this. The one difference is `adr_0061_text`: ADR-0062 arrived in the same squash, so the raw ADR-0061 section has one extra trailing newline. Under #455's trailing-whitespace normalization it hashes to the frozen value. Code and hashed docs therefore match at `4278667`, apart from that whitespace key (the private data inputs are not checked by the test). A byte-exact replay runs at `ccba48f`, which is kept on the remote branch above. Since #455, `adr_text` trims a section's trailing whitespace to a single newline, so ADRs appended later no longer change the hash. Under that rule the ADR-0061 text again hashes to the frozen value (`27015a93…`), but ADR-0056's does not. Before #454 and #455, v2's code hashes still matched `main`, and only the ADR-0061 text made the freeze historical. #454 changed `features.py` and #455 changed `validation.py`, and v2 hashes both files. The v2 freeze therefore stays historical, and replay at `ccba48f` remains the rule. #462 and #464 add further differences at HEAD, all intended for the next freeze version:
  - the spec amendments change the hashed `xpm-methodology.md` and `xpm-stack.md`;
  - `record()` now emits the #464 `b2b_matched` block, with `xpm-b2b-matched` pairs and the offset-head text, so that key differs from the v2 record too.

  The historical pair set is kept as `validation.GAME_B2B_MATCHED_V2`.
