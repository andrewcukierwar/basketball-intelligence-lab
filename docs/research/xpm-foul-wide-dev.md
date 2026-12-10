# `foul-wide` against `foul_state`: development-period study (#456)

## Why

In [xpm-validation-v2](xpm-validation-v2.md), the registered sub-form sensitivity `foul-wide` was the only sub-form arm whose interval excluded 0. It was slightly better than `xpm` on native possession MSE in Gold (−0.047 [−0.065, −0.027]) and in Silver (−0.039 [−0.068, −0.011]). Gold is previously inspected and Silver is development-exposed (ADR-0061), so that result cannot justify a change. Spec §7 also says sub-form arms never replace the primary. This study asks the question on development seasons only.

The two definitions (spec §3.3, `possessions.py`) are:
- **`foul_state`** (primary): the final 60 s of the 4th period or overtime, with the offense leading by 1 to 10.
- **`foul_state_wide`**: the final 120 s, with the offense leading by 1 to 12.

## Pre-declared criterion (committed before either arm was fit or scored for this study)

- **Data.** `xpm-possessions-v3` rows before 2023-07-01 only, which is the development view `select_hyperparameters` uses. No row dated 2023-07-01 or later is loaded for fitting or scoring.
- **Procedure.** This is the #26 / #353 development selection setup that chose the RAPM hyperparameters (spec §3.3, "Hyperparameters"):
  - eight fit origins: the four regular-season blocks of 2021–22 and of 2022–23;
  - a decayed ridge fit at each block cutoff, scored on that block's regular-season rows;
  - prediction = intercept + context + lineup sum;
  - error measured against unadjusted points per 100 (`y_raw`).
- **Arms.** The two arms differ only in the foul column:
  - `xpm`: target `y_w25`, full controls with `foul_state`;
  - `foul-wide`: the same, with `foul_state_wide`.
- **Hyperparameters.** Both arms use `xpm`'s selected values (h = 730, λ_O = 2,000, λ_D = 1,000), reused without reselection, following #24's rule that ablations do not re-tune.
- **Metric.** Pooled possession MSE over the eight blocks. The paired difference is `foul-wide` minus `xpm`, computed on identical rows.
- **Interval.**
  - A 95% percentile bootstrap over **calendar-date clusters**: 2,000 resamples, seed 456.
  - The rows carry no game ID, and a date nests its games, so this is more conservative than game clustering.
  - Within each date cluster the per-row squared-error differences are summed, and the pooled difference is the resampled sum divided by the resampled row count.
- **Decision rule.**
  - **Adopt `foul_state_wide`** only if the whole interval is below 0. Even then, it is adopted only as a recommendation for a future spec amendment and freeze version.
  - **Keep `foul_state`** if the whole interval is above 0.
  - **Inconclusive** otherwise. In that case the primary stays, because it is the registered definition (project plan rule 3).
- **Reported alongside, deciding nothing.**
  - Each season's paired difference.
  - The number of rows whose foul flag differs between the definitions.
  - The fitted foul coefficient (γ) in each arm.
- **Not done.** No hyperparameter reselection for `foul-wide`, no stack refit, and no game-view criterion. Any adoption needs a new freeze version, which this issue does not authorize.

## Results

Run at `72790ee` with the criterion unchanged since `0c1da10`. Rerun at `ea099ea` (#463), which adds the lineup-only score and the decomposition below; every earlier value reproduced exactly. A first run at `45d17eb` copied `DevScorer`'s scored-row mask instead of calling it; the rerun matches that run on every reported value. The aggregate is in [xpm-foul-wide-dev.json](xpm-foul-wide-dev.json).

- **Rows.** The script loads seasons starting 2016 through 2022, then keeps rows dated before 2023-07-01. The 1,825-day decay window behind the first origin (2021-10-01) starts on 2016-10-02, so this is the same weighted data `select_hyperparameters` sees. The latest row loaded is dated 2023-06-12. 418,731 regular-season possessions are scored on 329 dates. The run took 59 s (the #463 rerun 58 s).
- **Reproduction check.** `xpm`'s pooled MSE, 14,088.8215704, equals, to floating-point summation order (difference about 1e-11), the value the #353 selection recorded for h = 730, λ_O = 2,000, λ_D = 1,000 in `xpm-rapm-v3/selection.json`. The scoring here reproduces the selection procedure.

| Quantity | Value |
| --- | --- |
| Pooled MSE, `xpm` (`foul_state`) | 14,088.822 |
| Pooled MSE, `foul-wide` | 14,089.128 |
| **`foul-wide` − `xpm`, 95% date-clustered interval** | **+0.307 [+0.081, +0.509]** |
| **Verdict (pre-declared rule)** | **Keep `foul_state`**: `foul-wide` is worse on the development blocks |
| 2021-22 only | +0.754 [+0.466, +1.064] (208,789 rows) |
| 2022-23 only | −0.138 [−0.429, +0.159] (209,942 rows) |
| Rows flagged, 2021-23 regular season | `foul_state` 2,636; `foul_state_wide` 5,799; the definitions differ on 3,163 |

**Fitted foul coefficients by origin**, per 100 possessions in the offense's favour:

| Definition | Range across the eight origins |
| --- | --- |
| `foul_state` | +0.15 to +2.65 |
| `foul_state_wide` | −3.52 to −2.20 |

Widening the window adds 3,163 flagged possessions over the two seasons, and the coefficient's sign reverses. One plausible reading (Inferred, not tested): the narrow window isolates intentional-foul trips to the line, while the wide one mixes in ordinary clock-milking possessions. Either way, the study asks only which definition predicts held-out possessions better. On development data, the narrow one does.

## Correction (#463): the headline is a context-head artifact

The pre-declared metric scores intercept + **context** + lineup. The context head (controls @ γ) is fit inside the RAPM but never enters xPM's player ratings or v2's native possession predictor. A decomposition of the same 418,731 rows shows that the headline delta comes from that head, not from the ratings. The decomposition was proposed in an adversarial review and reproduced here. All of it is development-period (Experimental).

- **Rows whose foul flags differ.** There are 3,163 (0.75%). On these, `foul-wide` is *better*: −19.04 points² per row, summing to −60,216.
- **Identical rows.** On the 415,568 rows where both flags are the same, `foul-wide` loses +188,691, which is 147% of the net +128,475. Of that, +178,931 comes from the 16,613 identical `final_two_minutes` rows. Taking all 19,776 `final_two_minutes` rows, including the differing ones, the net is +118,715 (92.4%).
- **Why.** `foul_state_wide` (≤ 120 s, lead 1–12) is collinear with `final_two_minutes` (≤ 120 s). Swapping the foul flag moves the fitted context coefficients. At origin 2021-10-01:
  - γ[`final_two_minutes`] goes from +1.325 to +2.211;
  - γ[foul] goes from +1.891 to −2.242.

  The per-row context term changes by RMS 0.347 (maximum 3.85), against RMS 0.075 for the lineup sum.
- **Lineup-only score** (intercept + lineup, without controls @ γ, the part that feeds xPM's ratings):

| Quantity | Value |
| --- | --- |
| Pooled MSE, `xpm` / `foul-wide` | 14,114.539 / 14,114.555 |
| **`foul-wide` − `xpm`, 95% date-clustered interval** | **+0.015 [−0.018, +0.055]**: inconclusive |
| 2021-22 only | +0.083 [+0.029, +0.142] |
| 2022-23 only | −0.052 [−0.091, −0.011] |

- **What changes.** The operational decision stands: the pre-declared rule keeps the registered primary when the result is inconclusive, so `foul_state` stays and no spec change follows. The *explanation* changes.
  - On what feeds the ratings, `foul-wide` is not significantly worse. The two seasons point in opposite directions, and the difference is 20 times smaller than the headline. Caveat: each arm's intercepts were fit jointly with its context head, so the lineup-only score still carries the arm's average context offset through the intercept. It is closer to what feeds the ratings, not a pure lineup comparison.
  - The headline "+0.31, keep `foul_state`" mostly measures how the collinear context head absorbs the late-game window.
  - The pre-declared full-prediction verdict is kept as registered, with this decomposition beside it.

## Reading

- **The development result contradicts the v2 Gold and Silver sensitivity** (see the #463 correction above: on lineup-only scoring the development difference is inconclusive, so there is less to contradict). There, `foul-wide` was better by about 0.04–0.05.
  - The two results do not measure the same thing, and they use different seasons: 2021–23 development blocks here, 2023–26 there. v2 scores the full native predictor: the stack of R, M60, box and prior with a lagged LEBRON level. This study scores the RAPM block forecast that selected the hyperparameters.
  - The development difference rests on 2021-22. 2022-23 alone is inconclusive and leans toward `foul-wide`.
  - The Gold and Silver result had already been inspected, so it cannot overrule a pre-declared development criterion (ADR-0061).
- **Decision.** Under the pre-declared rule, `foul_state` stays the primary definition. Since #463 this rests on the registered-primary tie-break (lineup-only: inconclusive), not on `foul-wide` significantly hurting player ratings. No spec amendment and no freeze version follow from #456. `foul-wide` stays a registered sensitivity and is reported as before.
- **Evidence class.** Experimental (development seasons 2021–23 only; nothing tuned).
- **Not done.** As declared above:
  - no hyperparameter reselection for `foul-wide`;
  - no stack or game-view criterion;
  - no study of further foul definitions. Adding one would be a new sub-form search, which this issue does not authorize.

## Reproduction

```sh
python scripts/xpm_foul_wide_dev.py data data/processed/xpm-possessions-v3 docs/research/xpm-foul-wide-dev.json
```
