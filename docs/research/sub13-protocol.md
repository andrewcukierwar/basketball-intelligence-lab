# Sub-13 experiment protocol v1

**Original · 2026-12-19 · [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · written before new model scores**

Read the [audit](sub13-review.md) and [M12 contract](m12-contract.md) first. This is a retrospective experiment with development-exposed parents. Nothing here changes #680, #544, the live jobs or anyone's registration.

## Outcome and separation

Predict final home minus away points including OT on every oriented regular-season game in the #686 extended universe. Warm start in 2012–20. Develop only on season starts 2021 and 2022 (1,230 each). Report 2023 and 2024 individually and pooled as Gold, 2025 separately as Silver, and a game-weighted pooled summary for those three seasons. Require exact #536 IDs, dates, labels and counts (1,230 / 1,225 / 1,225). Retain every missing-input fallback. Reject nonfinite, duplicate or missing predictions. No playoff or 2026–27 inputs. No selection from stress, external ratings, markets, realized rotations or actual starters. Earlier outcomes update only the fixed rolling procedures. No independent evidence claim from any of these years.

Freeze the code and protocol before scoring. Save the development decision and its digest before the stress run. A change affecting predictions requires a numbered amendment, disclosure of exposed results and fresh evaluation. Keep scores and fitted parameters private at game level.

## Inputs at each origin

- Reproduce #686 B, fixed #684 final-r1 ratings and #536. Prior-day boxes are retrospective proxies. Use only ratings available on or before that date with earlier residual fits. Keep zero contribution for unrated players. No current-game appearance indicator. Derived form uses only games known strictly before the date, with the #686 one-day maturity lag.
- Use #669 full-v6. Fix each origin to 30 minutes before the first printed scheduled tip. Use the latest complete document at or before that origin. A changed tip visible by the deadline, ambiguous team, invalid report or absence of evidence invokes a flagged pure39 fallback. Unresolved names make no adjustment. Team and player identity are joins only. Do not use final ESPN tip, posting lag guesses, eventual schedule flags or future roster participation. Repeat at 90 minutes as a sensitivity with no decision weight.
- Use only pure39's prior ten-game pool, including prior-season fallback and last-team filtering. Score realized regulation-normalized minutes **after** forecasting over the union of candidate players and actual participants, equal player weight per team, equal team weight per game. Report MAE, RMSE and share assigned to participants. Keep forecast minutes separate from historical outcomes.

## Workload arms and development choice

1. **pure39** uses the original last-ten positive minute totals scaled to 240.
2. **out** removes confirmed absences. **weighted** uses #170's 0 / .25 / .5 / .85 / 1 for Out / Doubtful / Questionable / Probable / Available. Keep unlisted players at their original weight.
3. **return** estimates minutes conditional on playing from the last five positive, regulation-normalized workloads in that pool. Shrink the active fraction toward recent participation (last three team games and full ten-game window equally weighted). For players explicitly listed or absent recently with a usable report, condition on availability instead of charging the same absence twice. Blend conditional workloads with prior volume, then redistribute lost minutes proportionally subject to a 48-minute ceiling. Freeze the exact formula in code before scoring. Unsupported teams, including fewer than five remaining players, keep pure39 with a recorded reason.

Select lowest pooled minute MAE among adjusted arms that beat pure39 in each development season, breaking ties in listed order. Otherwise retain pure39. Use one common union across arms. Report heavy-absence games (at least 30 pure39 minutes explicitly Out across both sides) and games with a missing/unsupported submission. A workload win buys only a margin experiment.

## Margin arms and decision

- **B** repeats v2 B on all years. **Minutes** replaces slot sums with the selected minutes from 2021 on, preserving the entire earlier training pool. Use the same context and pace, weekly ridge penalties, calibration and maturation. Replay all fixed minutes choices on development as diagnostics only.
- **Rotation** adds a shrinkage correction to Minutes for projected strength change relative to pure39, lost minutes and concentration of absences, plus the team's recent opponent-adjusted margin residual. Measure residuals against prior pregame predictions, keep signs team-relative and discount across time. The interaction of roster changes with prior overperformance tests whether recent strength still transfers. Use a fixed ridge fit of earlier out-of-fold errors with a zero-correction prior. No team identity dummies. Predeclare exact scales and penalties in code. No hyperparameter sweep. Use earlier-season out-of-fold probability calibration.
- Choose the lowest pooled development RMSE of Minutes and Rotation that improves on B in both seasons and raises pooled log loss by at most 0.001. Ties prefer Minutes. If neither qualifies, retain B and describe the fixed Rotation experiment as a failed-screen diagnostic. Preserve the preselected arm and its own minutes through stress. Include a fixed equal-weight average with the matched ensemble as a descriptive stress-only diagnostic, never a candidate.

## Comparison and stopping rules

Score all three stress seasons once on exactly shared keys. Use #536's original team and ten individual arms, selected B, full ten-arm and the same full ensemble on challenger minutes with original weights. Require original-minute replay parity per game. Use #570's fixed sigma for both ensemble probabilities. Report RMSE, MSE gap to 169, MAE, signed bias, log loss, Brier, probability bias, calibration and coverage. For the primary comparison bootstrap complete Monday weeks, 10,000 draws with seed 535, recomputing each paired difference. Include whole-game sensitivity and absolute RMSE intervals. Descriptive breakdowns have no vote.

For an **offline advance** require a passed development screen and, on both Gold pooled and Silver, point improvement of at least max(0.05, 1% relative) over each full reference with upper 95% paired week bound below zero. Require log loss degradation ≤0.001 versus each, absolute margin bias ≤1 and absolute win bias ≤0.02. Require at least 95% both-team report support per cohort. Otherwise retain the incumbent. Evaluate each hurdle jointly. Report sub-13 separately, with no rounding at the threshold. For a future superiority claim require fresh registration, sufficient paired power and witnessed coverage. Plan an absolute-target claim using an upper 95% bound below 13.

Only after the decision file exists, run a separate #671 closing spread diagnostic on common game IDs. Use negative home spread. Report missing lines and the same-key model RMSE. Market diagnostics cannot modify forecasts or the decision.

## Amendment 1 · December 19, 2026

Opus identified a protocol mismatch in the first development screen (5445c29). Unlisted players who missed a recent game received a second participation discount. The [first screen](sub13-model.md#superseded-first-development-run) is exposed and superseded. No new Gold or Silver predictions had been scored.

Define recently absent as zero minutes in at least one of the last three available team games. On a usable report only, remove the extra participation discount for these players. Explicit status still takes precedence. This is a hypothesis about return workloads. An omission does not establish medical clearance or participation. Freeze the corrected code, recompute the development decision, and use that decision even if the original screen performed better. All other rules remain fixed.
