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

## Superseded first development run

**Experimental.** The clean pre-score commit 5445c29 produced [the aggregate decision](sub13-development.json) with SHA-256 `beb46d4a0c1c9ff97d927c65c3be309aa8259a5fe6f8bae332df915e742d8298`. Both development seasons had 1,230 games. The corrected ratings have development-tuned ancestry.

| Minutes rule | MAE | RMSE | Minute share on participants | Margin RMSE with B head |
|---|---:|---:|---:|---:|
| pure39 | 7.309 | 10.244 | 83.51% | 13.382 |
| Out only | 5.541 | 8.195 | 94.31% | 13.230 |
| Status weighted | 5.552 | 8.169 | 94.52% | 13.231 |
| Return | 5.178 | 7.648 | 94.78% | 13.228 |

**First screen.** Return was selected. It had the lowest workload MAE and beat pure39 in each season. Out-only removal captured almost all the margin gain before any team correction. Of 4,920 team-games, 38 lacked a team report, four had a tip change and one lacked enough available players. All stayed in the score.

| Model | 2021–22 RMSE | 2022–23 RMSE | Pooled RMSE | Pooled log loss |
|---|---:|---:|---:|---:|
| Original B | 13.980 | 12.755 | 13.382 | 0.62988 |
| B with Return | 13.800 | 12.631 | 13.228 | 0.62173 |
| Rotation with Return | 13.772 | 12.588 | 13.193 | 0.62006 |

**Superseded.** This run selected Rotation with Return. The prior comparator was already below 13 in 2022–23. The pooled score remains above 13. Opus found a mismatch in the unlisted return rule after this development run. This result is retained solely for audit. It cannot choose a stress arm. No Gold or Silver challenger was scored.

## Amendment 1 · Operative Return rule

The original rule above applies to unlisted players with positive minutes in every one of the last three available team games. If an unlisted player missed any of those games and the team has a usable report, use 0.75 C + 0.25 M. Listed status overrides the assumption. The absence features remain visible when a thin rotation forces a pure39 fallback. The rotation probability fit includes the uncorrected 2012 warm season and uses the frozen normal fallback when fewer than 200 prior calibration rows exist. See [the amendment](sub13-protocol.md#amendment-1--december-19-2026). Store the corrected decision separately.
