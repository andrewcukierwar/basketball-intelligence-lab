# Does last season’s passing still matter after the rotation changes?

**#738 · December 19, 2026 · Historical development only · Locked before model scores**

The [historical comparison](sub13-results.md) left an uncertain 0.030 RMSE improvement at matched minutes. [More accurate workloads](sub13-role-results.md) did little for development game errors. This test isolates whether players who set up the assist on a made shot bring information beyond conventional assists, pass volume and the existing player ratings. The [daily tracking proposal](sub13-readiness.md#recommended-order-for-the-next-proposal) would have to beat a lagged baseline. There are no per-game #672 records here.

## Clock and controls

Use exactly the #728 warm pool, 2012–13 through 2022–23. Preserve the original prior-only pure39 minutes through 2020–21, then T−30 Return, every fallback and the earlier-season calibration procedure. Verify all original development minute summaries and Rotation scores before grading new arms. Score the same 1,230 regular games in each of 2021–22 and 2022–23 including overtime. Retain every game and every projected player. These development years have already been inspected. No stress computation, selection on prices, external labels, current-game rosters or enrollment.

For a target season **starting** in year Y, use only the completed previous regular season, **ending** in Y. From 2014 through 2022, join the #686 pinned prior player boxes and the #487 SportsDataverse LeagueDash `player_tracking_passing_Y.parquet` regular-season totals on NBA player ID alone. The 2021–22 forecast uses the 2021 file, never the 2022 file. No franchise filter on last year's stats. All source box games must have matured before the first target game. The manifest of the nine file hashes is pinned before fitting. Exclude postseason rows from both inputs. Reject duplicate keys and invalid counts. These retrospective files may include revisions. They are not proof of pregame delivery. Use no new collector or mirror.

## Nested predictions

1. **Rotation** is the unchanged [#728 forecast](sub13-model.md). Each other arm adds a single ridge fit on its earlier out-of-fold margin errors, with the following nested columns.
2. **Box** uses prior ordinary assists from official player boxes. For a player with A assists in M minutes, let a be league assists per minute across the same prior regular season. The column is `36 (A − a M) / (M + 500) / 2`. Unknown players contribute zero after centering.
3. **Volume** uses Box plus prior passes made per 36 tracked minutes. Use the same expression with tracking passes P, tracked minutes and the corresponding tracking league rate, dividing by 15 instead of 2. Both tracking columns require at least 100 prior passes and a positive prior box exposure. Otherwise use zero for both. Compute both tracking league rates over the eligible players only.
4. **Secondary** uses Volume plus secondary assists per 100 passes. For S secondary assists and league rate s per pass the column is `100 (S − s P) / (P + 500) / 0.5`. This is the only arm eligible to advance. Additional controls have no vote as candidates.

Use each player's projected minutes divided by 48 to sum the columns by team. Take home minus away. The centering, shrinkage and scales are fixed. Use no interactions or hyperparameter search. Each week refit the three separate no-intercept ridge regressions with penalty 196 per coefficient on games from 2014–15 onward whose game day plus one is strictly earlier than the first game day of that Monday week. Keep Rotation before 30 usable games. During warm-up the score is unchanged. Use the previous seasons' out-of-fold forecasts and strictly matured results for each arm's #728 Platt refit (200 games required, otherwise the #686 normal scale).

## What qualifies

Report projected minute coverage for ordinary assists and tracking, reasons for missing tracking, margin RMSE, signed bias, probability bias, log loss, Brier, calibration slope and MSE above 169. Compare all pairs on both years and pooled. Resample entire Monday weeks together with 10,000 draws and seed 535, recomputing game-weighted RMSE per draw.

Require at least 80% of projected minutes covered by tracking in each year. Secondary must improve on Rotation and Volume in both years, beat Box pooled, cut pooled RMSE by ≥0.05 against Rotation and ≥0.01 against Volume, with both pooled paired upper 95% endpoints below zero. Pooled log loss may rise by at most 0.001 against each of Rotation and Volume. Require absolute pooled margin bias ≤1 and win bias ≤0.02. Compare unrounded values.

Stop on any failure. Preserve the result and keep the incumbent. Even a pass supports only a proposal for fresh evidence. The incremental question here concerns lagged season totals. Nothing here tests within-season changes or justifies using later totals to reconstruct them.
