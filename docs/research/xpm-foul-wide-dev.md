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

Run at `72790ee` with the criterion unchanged since `0c1da10`. A first run at `45d17eb` copied `DevScorer`'s scored-row mask instead of calling it; the rerun matches that run on every reported value. The aggregate is in [xpm-foul-wide-dev.json](xpm-foul-wide-dev.json).

- **Rows.** The script loads seasons starting 2016 through 2022, then keeps rows dated before 2023-07-01. The 1,825-day decay window behind the first origin (2021-10-01) starts on 2016-10-02, so this is the same weighted data `select_hyperparameters` sees. The latest row loaded is dated 2023-06-12. 418,731 regular-season possessions are scored on 329 dates. The run took 59 s.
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

## Reading

- **The development result contradicts the v2 Gold and Silver sensitivity.** There, `foul-wide` was better by about 0.04–0.05.
  - The two results do not measure the same thing, and they use different seasons: 2021–23 development blocks here, 2023–26 there. v2 scores the full native predictor: the stack of R, M60, box and prior with a lagged LEBRON level. This study scores the RAPM block forecast that selected the hyperparameters.
  - The development difference rests on 2021-22. 2022-23 alone is inconclusive and leans toward `foul-wide`.
  - The Gold and Silver result had already been inspected, so it cannot overrule a pre-declared development criterion (ADR-0061).
- **Decision.** Under the pre-declared rule, `foul_state` stays the primary definition. No spec amendment and no freeze version follow from #456. `foul-wide` stays a registered sensitivity and is reported as before.
- **Evidence class.** Experimental (development seasons 2021–23 only; nothing tuned).
- **Not done.** As declared above:
  - no hyperparameter reselection for `foul-wide`;
  - no stack or game-view criterion;
  - no study of further foul definitions. Adding one would be a new sub-form search, which this issue does not authorize.

## Reproduction

```sh
python scripts/xpm_foul_wide_dev.py data data/processed/xpm-possessions-v3 docs/research/xpm-foul-wide-dev.json
```
