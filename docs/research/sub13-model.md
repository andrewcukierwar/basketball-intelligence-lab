# Workloads and rotation corrections

**Original · #727 and #728 · 2026-12-19**. This specifies the remaining constants in the [prescoring protocol](sub13-protocol.md) at faef9b2. The [report selector](sub13-reports-726.md) and the initial decision code are committed before development scoring. No new enrollment.

**Workload.** Use the #39 prior ten-game pool. Apply the 48-minute proportional cap to every adjusted vector. If fewer than five players remain, use the historical control on that team and record it as unsupported. Unresolved-only reports are unsupported. In the return arm, let C be the mean of the last five positive, team-total-normalized minutes in the window, and M the original #39 minutes. A named player gets (0.75 C + 0.25 M) times the listed status factor. An unlisted player gets 0.75 C times an active fraction plus 0.25 M. The fraction averages the proportions played over the last three and ten team games available. A player with no prior membership never enters via the identity crosswalk.

**Margin.** Replace the pure39 slot sum in #686 B from 2021 on, including the pace interaction. Keep the same ridge head and weekly out-of-fold calibration. If no workloads qualify, run the margin comparison on pure39 with no substitution. The separately identifiable absence features still enter Rotation.

**Rotation.** For each team, accumulate signed pregame Minutes model residuals from games known strictly before today. A label becomes known the day after play. Weight by age since known, half-life 45 days, maximum 180, with 15 zero-error games of prior weight. The correction predicts the home residual on five features with no intercept.

1. Updated home-minus-away slot sum minus the original.
2. Away minus home total projected minutes Out, divided by 30.
3. Same for each team's largest single absence.
4. Home minus away residual average.
5. Home residual average times minutes Out minus its away equivalent, divided by 60.

Use a zero-centered ridge penalty of 196 on each coefficient, roughly a one-point prior standard deviation per feature with 14 points of noise. Train weekly on matured out-of-fold errors from 2013 on. Require 30 games, otherwise keep Minutes. Use the first game of the Monday week as checkpoint per #686. Refit Platt probabilities from earlier-season out-of-fold predictions with at least 200 games. Before coverage, the injury channels stay zero. This isolates recent surprise beyond the projected rotation and opponent.

**Decision.** Never give the diagnostic arms a vote. Apply the two-season and log-loss constraints to Minutes and Rotation only. A failed screen preserves B and a diagnostic Rotation result. At stress, 1% is relative to each comparator's RMSE in that cohort. Do not use scored outcomes for a second selection.

```sh
python -m bil.evaluation.sub13_development --data "$ROOT/data" \
   --ratings "$V2/684/final-r1/ratings.csv" --output "$OUT/development.json"
```

Use the [same environment and paths](sub13-review.md#reproduce-725). The runner requires a clean source tree and exclusive output outside the repository. Record its SHA-256 before stress.
