# Shooting-adjusted team form at unchanged minutes

**#734 · Original historical development experiment · December 19, 2026 · before scoring**

The [matched comparison](sub13-results.md) left little advantage once minutes were equal. Can earlier opponents and shooting outcomes explain persistent errors of the fixed [Return + Rotation](sub13-model.md) prediction? This is a separate development experiment. It does not alter that model, any scores, prospective gates, production inputs or registration. Prior #547 addressed impact training labels. #639 tested residual states on other bases.

## Population and controls

Use the pinned #686 warm history for 2012–22, with the same oriented regular-season target (final home minus away including OT) and 13,208 total games. The only scoring sample is 2021–22 and 2022–23, 1,230 games apiece. Both are development-exposed. Stop on any drift from the amended selection's minute summaries and Rotation scores. Do not open new stress forecasts or read external lines, 2023–26 labels or realized current-game rosters as predictors. The shared #669 and ratings files cover more years. Join only the eligible earlier inputs at each origin.

Use three arms. Rotation is unchanged. Raw adds an opponent-adjusted estimate of team form. Adjusted adds the identical estimate with a historical conversion correction. Both use exactly Rotation's T−30 Return minutes, players, context, game IDs and prior model. No arm is a tuning candidate for the other.

## Estimator

1. Use pinned #686 player boxes on these regular games. Check team identities, dates, scoring totals and completeness. At game date D, only labels with game date + one day strictly before D may enter any estimate, including shooter rates. For each shooter, sum made shots and attempts over the previous season and current season to date, within this history. Start empty in 2012. Append a fixed prior of 300 attempts at 35.5% for threes and 120 at 76% for free throws. These are design constants. No future league averages.
2. After each game, define a team's conversion surprise as the sum of three times (made threes minus expected makes) and (made free throws minus expected makes). Use actual attempts only to describe that completed game. Raw form uses the realized home margin less that game's out-of-fold Minutes forecast. Adjusted subtracts the home surprise and adds the away surprise to that raw residual. This preserves opportunity counts. It can also remove genuine shooting signal, so keep the raw ablation. No causal luck claim.
3. For each date solve a weighted least-squares team rating on each residual. Give the prior home team +1 and away team −1. Use only labels matured 1–180 days ago with a 45-day half-life from maturity. Add a ridge penalty of 15 times the sum of squared ratings. An unseen team has zero rating. Use the predicted home-minus-away rating gap as the sole incremental signal. These scales follow #728. The simultaneous solve adjusts for opponents with persistent residuals.
4. Fit one coefficient per arm on **prior** out-of-fold Rotation errors, through the origin with penalty 196 and no intercept. Refit at the first game of the Monday week using matured games since 2013. Until there are 30, keep Rotation. Use the same earlier-season Platt refit as #728 on each arm's out-of-fold predictions. No changes to the final margin targets and no coefficient search.

## Screen and stop

On identical games, report both seasons and pooled scores with mean signed error, log loss, Brier, win bias, calibration and paired 95% differences (complete Monday weeks, 10,000 draws, seed 535). Require Adjusted to beat Rotation in both seasons, improve pooled RMSE by ≥0.05, beat Raw pooled, degrade pooled log loss vs Rotation by ≤0.001, and keep absolute margin and win biases ≤1 and ≤0.02. Also report distance to 13. Only Adjusted is eligible. Use no information from the exposed stress table to choose parameters or switch candidates.

A failure ends this test. Preserve the negative result without a rescue variant. A pass can motivate a separately reviewed future evaluation. It cannot establish either superiority or sub-13 performance. In both cases keep the incumbent and #729 decision unchanged.
