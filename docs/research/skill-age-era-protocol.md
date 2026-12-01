# Next-game age and league-era Skills comparison

Issue #243 uses the independently reviewed [#244 panel](skill-age-era-panel.md), pinned at manifest SHA-256 `0324a0a5a1a2396c9ed22b56fa46b49aa3773ad74f0919baca44550a27d6d4c0`. Reuse the season-specific #148 Skills bundles for all four origins and verify the archived manifest at `6d988c3af63c0034674e50824221de030bf64729928c6f93044a8c96bc91c697`. Check the fitted bundle IDs, parent hashes, source views, and cutoffs. Freeze the incumbent forecast from the original Skills snapshot semantics and demonstrate parity if a batched implementation is used.

Fit corrections on the 2021–22 and 2022–23 regular seasons. Freeze their coefficients once before either 2023–24 or 2024–25 outcome is used for evaluation. Each outer prediction may use earlier appearances under the original Skills history clock, but correction coefficients remain fixed. Dates are Eastern played dates. Pool earlier regular-season and playoff appearances as the incumbent does. Report playoffs separately and descriptively. Use no later season or external EPM labels.

## Forecasts

Use the original next-game targets and exposure units, with binomial likelihood for fraction features and Poisson likelihood for per-36 counts. Use the incumbent estimate as a fixed offset in logit or log space after the original scoring clip. Fit separate corrections for each feature using total negative log likelihood divided by total exposure, plus a squared-coefficient penalty of 0.01 with no fitted intercept. Use the natural-parameter likelihood during fitting and retain the original clipping in the independent scorer. Constrain each coefficient to [−1, +1]. This is a paired correction test with frozen hyperparameters.

- **Frozen Skills** uses the incumbent rate.
- **Age** adds a smooth cubic in age, with no constant term. Center age at 27, scale by 10, and clip the resulting value to [−1, +1].
- **Era** adds the difference between the season-to-date and three-prior-seasons-plus-current league rates on the response link scale. Clip the difference to [−1, +1] and multiply it by current-season exposure divided by that exposure plus 1,000. Exposure is attempts for fractions and 36-minute units for counts.
- **Additive** fits both main effects on the same design. It controls the interaction diagnostic.
- **Interaction** fits both main effects and the product of linear age and era. Compare it with Additive before attributing a gain to interaction.

Missing age contributes zero to age terms. Missing league information or zero league exposure contributes zero to era terms. The additive and interaction arms retain any other available main effect. Player-date keys absent from the panel retain all incumbent behavior. A forecast with an undefined incumbent for that statistic remains undefined for every arm. Retain these keys in coverage and exclude them from every arm's loss denominator.

## Scoring and decision

Freeze the common forecast population on verified game, player, Eastern date, season and feature keys. The fit phase projects outer game identities and strictly earlier observations for the incumbent history. It writes forecasts without current-game targets or exposures. After checking receipt hashes, the separate scorer joins the exact versioned appearances and applies one common observed-positive-exposure mask to every arm. Score each statistic using negative log likelihood per unit of exposure and exposure-weighted rate MSE. Aggregate across statistics by taking an equal-weight mean of their per-unit loss differences over the complete common statistic set. Preserve numerator and exposure sums in paired bootstrap draws.

Use 2,000 paired draws with seed 243. Cluster separately by whole game and Monday-start week and report both percentile 95% intervals. Give pooled and per-season results and descriptive slices for verified and missing age, age under 24, 24 to under 30 and 30 or older, under 20 prior appearances, and first observed in the current season within the panel's history window. Report cohort counts and empty slices.

An adjustment advances as exposed development evidence only if pooled regular-season mean loss improves by at least 0.001 nats per exposure unit versus Frozen Skills, both clustered upper bounds are below zero, both seasonal point differences favor the adjustment, and no feature worsens by 0.005 nats per exposure unit with both lower bounds above zero. Apply the same improvement and sign criteria to Interaction versus Additive before advancing an interaction claim. Exposure ratios, cohorts, fit success and unavailable comparisons must be reported. An unavailable gate or failed threshold retains the reference. These thresholds are experiment choices frozen ahead of evaluation. Any downstream fit under #246 requires its own registration.

Independently review the exact fit code and the separate score code before their corresponding archive execution. Publish aggregates, receipt pins and failed gates.
