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

Pending. This section is filled in after the run, without editing the criterion above.
