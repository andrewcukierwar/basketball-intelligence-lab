# M12 targets and forward readiness

**No-go on December 19, 2026 · #730 · [Historical evidence](sub13-results.md) · [Tracker #723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723)**

Keep the ten-arm incumbent. Register no games. This is a separate research decision. It changes no job, signed schedule, trial, cutoff or [#680 lean-control registration](m12-preregistration-v2-issue-680.md).

## Updated research targets

**December 19, 2026 · Applies to future work.** Keep forecasting the final home margin including overtime 30 minutes before the scheduled tip. Use **Ten + Return** as the research benchmark. This is the original ten-arm ensemble with its weights fixed and the projected minutes updated from the T−30 injury report. Retain the registered incumbent until fresh evidence supports a change.

| Question | Measure on the same games | Current historical result |
| --- | --- | --- |
| Do the updated minutes help the ensemble? | Ten + Return minus original Ten | 13.893 − 14.096 = **−0.203** |
| Does the new model add value with those minutes? | Rotation + Return minus Ten + Return | **−0.030** with paired weekly 95% interval **−0.111 to +0.053** |
| How far is the forecast from the closing spread? | Frozen T−30 prediction RMSE minus closing RMSE | Rotation + Return **+0.194** (95% **+0.100 to +0.288**). Ten + Return **+0.224**. |

These are [exposed historical results](sub13-results.md) on 3,680 games. Negative differences favor the first model. The first row is a descriptive comparison. The second row's interval cannot establish the first row's uncertainty.

1. **Decide on paired improvement.** For a new model, aim for a 0.20 RMSE reduction against Ten + Return when planning sample size. Keep the existing minimum of the greater of 0.05 points and 1% of each control's RMSE, with the paired weekly 95% upper endpoint below zero. That minimum is about 0.139 at 13.893. Retain the original Ten control and the safety checks below. If a candidate changes minutes, also compare against Ten with those exact minutes. Predeclare the comparisons and estimate joint power for the actual set of controls.
2. **Track the closing gap toward zero.** Compute it only after the model decision, using the [isolated closing evaluator](sub13-results.md#closing-spread-after-the-decision). Report coverage, missing lines and paired uncertainty on the intersection. Do not exclude games without lines from the main evaluation. The close can use later information. A gap of zero means equal RMSE on the common games. Neither the close nor its residuals can guide model training, calibration, tuning or selection.
3. **Keep 13 as a stretch goal.** Report absolute RMSE, season variation and uncertainty. Beating 13 on the historical sample would require beating the closing spread by roughly 0.67 RMSE. A closing price does not set a mathematical error floor. A claim below 13 still needs an independently powered future test.

The original [#729 decision](sub13-results.md#decision-and-uncertainty), the [#738 screen](sub13-passing-protocol.md) and every prospective registration keep their original rules.

## What blocks a future test

| Requirement | Evidence | Consequence |
| --- | --- | --- |
| Earn a comparison on earlier evidence | Independent recalculation from the sealed ledger reproduced all 95 score blocks, 30 intervals and 60 gate values. The original ten-arm forecasts replayed exactly. Matched gains were only 0.042 on Gold and 0.006 on Silver. | **Fail.** Both matched gains and both paired intervals missed. Historical prices and the half blend cannot rescue the candidate. |
| Supply a genuinely new window | Both development seasons and all three stress seasons have exposed ancestors. Prior boxes, identities and printed clocks are retrospective proxies. | **Fail.** No season establishes a prospective effect. No fresh denominator or receipt set was registered for #723. |
| Deliver every forecast | The archived #684 ratings end at the historical boundary. The candidate consumes #669 historical reports and matured boxes. No qualified live ratings, report-to-Return path or live weekly correction state is attached. | **Fail.** Historical replay parity does not certify a scheduled producer. Require independent as-of replay of rating, identity, status, minutes, coefficients and predictions. |
| Deliver both full controls | [#638](m12-live-qualification-issue-638.md) qualified zero of ten under the original identities. The later [#679](m12-v2-lean-qualification-issue-679.md) rehearsal tested three separately registered producers, with a conditional EI and missing EPM origin on one date. | **Fail.** Neither original nor minutes-matched full ten-arm delivery is demonstrated. A three-arm sample cannot stand in. |
| Obtain independent witnesses | [#724](m12-offline-sealer-recovery-issue-724.md) passed three replay receipt chains with an isolated locked environment. Live [#704](m12-live-burnin-issue-704.md) evidence for Dec 16–18 shows 0/28 timely verified seals. On Dec 19 at 06:11 ET the optimistic bound remained 86/114 against 109 required. | **Fail.** The Dec 14 schedule pin cannot pass its 95% burn-in. No later repair can backdate those games. The installed service still needs a separately authorized switch and new evidence. |
| Adequate evidence for both claims | Historical paired gain over matched is 0.030 vs a 0.139 point minimum. The 95% weekly RMSE interval is 13.505 to 14.239. | **Fail.** More games cannot turn the observed effect into a practical win. Greater predictive improvement is necessary. |

## How many games would be informative?

**Experimental planning estimates.** The 3,680 shared rows contain 75 Monday weeks. For one arm, sum `(squared error − MSE) / (2 × RMSE)` by week. For a difference, subtract the control influence before summing. The standard error is the root sum of squared cluster totals divided by games with the finite-cluster correction. It is 0.04865 against original, 0.04248 against matched, and 0.18871 for the absolute RMSE. This retains within-week dependence and paired errors. It does not capture future rule changes or arbitrary correlation across weeks and seasons.

The [frozen calculation](sub13-stress-a1.json) scales these SEs by the inverse square root of games. For each control separately require a gain at least max(0.05, 1% of its RMSE) and a two-sided 95% interval with upper bound below zero. Use normal quantiles 1.960 and 0.842 to plan for 80% passage. A true effect at or below the practical floor cannot meet that planning requirement.

| Assumed gain over the named control | Original paired games | Matched paired games |
| ---: | ---: | ---: |
| 0.15 | 75,478 | 38,389 |
| 0.20 | 1,770 | 1,304 |
| 0.35 | 559 | 426 |
| 0.50 | 274 | 209 |

These are marginal counts. For the absolute claim the true RMSE must be below 13 by a meaningful margin. To put the upper endpoint of a two-sided 95% interval below 13 with 80% probability, the same local approximation needs **4,115** games at 12.5, **25,717** at 12.8, or **102,865** at 12.9. At 95% receipt coverage even 4,115 paired games require at least 4,332 scheduled. Small improvements near a threshold are extremely hard to establish. Extrapolations across many seasons illustrate scale and cannot support a promise about future variance.

**Two controls together.** [Reproduce](sub13-results.md#reproduction-and-independent-checks) with the existing [#637 simulator](m12-panels-issue-637.md) on the sealed triples. Scale the challenger errors to a stated gain over the stronger matched control. Leave both reference errors fixed and resample entire weeks together. Use 5,000 trials per cell, seed 535, and the simulator's 1.96 SE approximation to the interval. Historical weeks average 49 games. Assume full receipts, at least 20 weeks and no extra vetoes. These are conditional passage rates for both **margin** hurdles. Bias, log loss, support and absolute-target gates can reduce overall success further.

| Assumed gain over matched | 25 weeks | 50 weeks | 75 weeks | 100 weeks |
| ---: | ---: | ---: | ---: | ---: |
| 0.030 (observed) | 5.80% | 1.42% | 0.40% | 0.04% |
| 0.150 | 54.12% | 57.32% | 59.44% | 61.14% |
| 0.200 | 78.66% | 88.50% | 92.72% | 95.94% |
| 0.350 | 99.74% | 100% | 100% | 100% |

With an effect below the practical hurdle, more weeks reduce the chance of passing by luck. The observed improvement is a poor basis for a trial. A true 0.20 over matched might support a relative test across two full seasons. That would still leave the hypothetical model around 13.69. The scaled errors are scenarios, with no assumption that an available model can produce them. A simulated 100% means all 5,000 trials passed.

## Requirements for a new proposal

**Original, conditional and unregistered.** Carry forward the [two-control safeguards](m12-prospective-readiness-issue-649.md). A new candidate would need all of the following before actual enrollment.

1. Freeze source, environment, priors, fit schedule, model identity, controls, fallbacks, calibrated probabilities and analysis plan before the first unseen origin. Demonstrate live-equivalent replay of the full bundle and obtain independent review. Pin the future regular-season schedule by NBA ID with teams, orientation, ET date, neutral status and tip. Define the fixed start and end dates, reschedule rule and label revision deadline in the registration. Include every regular game played inside the window once, including in-window reschedules. Log removals, moves and additions against the witnessed starting schedule.
2. Propose T−30 from the sealed schedule. Freeze pre-origin report, identity and prior box versions, timestamps and input digests. Accept only information received by the cutoff. Reject unverified schedule revisions. Use reason-coded fallbacks for missing reports and record support independently of forecast coverage. Require a complete immutable bundle of all point and probability forecasts, model versions, rotations, receipt bindings and raw signatures. Independently witness the schedule, actual tip and bundle times. Require the forecast receipt by the cutoff and strictly before actual tip. No after-tip reconstruction.
3. Count a late, invalid, ambiguous or unmatched bundle as a miss for all arms. Keep all misses in the coverage denominator. Score exactly the common eligible games and show all miss reasons. Require at least 95% complete bundles and 95% both-team support, at least 20 nonempty weeks, and a predeclared game count powered for both controls with at least 80% estimated joint passage under defensible effects and observed delivery loss. Insufficient information yields no claim. A separate absolute claim needs its own power calculation.
4. During collection inspect receipt and integrity counts only. Allow the locked rolling update on strictly matured prior labels. Freeze official final scores including OT under the agreed revision deadline. Grade once after the fixed end, no interim score looks or optional extension. Test paired weeks, full reference and same-minute reference, 1%/0.05 minimum, upper bound below zero, log-loss harm ≤0.001, absolute margin bias ≤1 point and absolute home-win bias ≤0.02. Retain the registered safety slices. Report absolute RMSE separately with upper bound strictly below 13 for a sub-13 claim. Require independent score reproduction.

## What the development tests showed

The suggested shooting adjustment ran as [#734](sub13-form-results.md) at fixed Return minutes. It failed development against Rotation and the raw-error alternative. The independent [#735 workload test](sub13-role-results.md) improved minute MAE by 13.9% and left margin RMSE effectively unchanged. Keep those negative game results and leave the three stress seasons sealed. The workload improvement can support future player-minute research.

The [#738 lagged passing test](sub13-passing-results.md) found no useful incremental margin improvement from last season's secondary assists. Adding the rate to pass volume changed RMSE by +0.0010. All three experiments are complete. The per-game tracking proposal remains separate.

## The size of the stretch goal

The original ensemble had MSE 198.694, the same-minute ensemble 193.014 and the challenger 192.177. On the historical sample the challenger closed **21.95%** of the original gap to 169. Changing only the ensemble's minutes recovered **87.15%** of the challenger's MSE improvement. That is a descriptive comparison, with no causal allocation implied.

Let *e* equal the actual margin minus the challenger, and *x* the change to the next prediction. Beating 13 on this same error scale would require `2 mean(x e) − mean(x²) > 23.177`. Even with perfect hindsight scaling, a single new signal would have to explain more than **12.06%** of the remaining squared error. Equivalently its absolute uncentered correlation with the residual would have to exceed 0.347. This is a feasibility calculation. Never use stress residuals to choose or scale a model. Future game variance can differ.

## Recommended order for the next proposal

1. **Isolate the minutes change first.** Compare Ten + Return directly with the original Ten before considering any new model. Hold the ensemble weights, ratings and forecast cutoff fixed. The historical 0.203 gain warrants a separate test despite the failed Rotation comparison. Require paired improvement over original Ten and check calibration, coverage and fallbacks on a fresh schedule before promoting the change. No producer or incumbent was switched.
2. **Restore verifiable delivery before a trial.** The isolated [#724 rehearsal](m12-offline-sealer-recovery-issue-724.md) worked offline. A separately approved installation, live-equivalent replay of all controls and a new independently witnessed burn-in are still needed. Preserve the original misses, apply the [forward requirements](#requirements-for-a-new-proposal) and freeze each comparison before enrollment.
3. **Separate faster information from a better model.** The T−90 diagnostic was 13.910 versus 13.863 at T−30. To study later status changes, record confirmed starters and late scratches with independent receipt times. Compare identical models on a separate, predeclared later clock and on T−30. Never backfill late news into the T−30 forecast. The observed difference does not establish what a later cutoff would gain.
4. **Prioritize changes in roles and opponents over more single-stat tests.** With the clock fixed, distinguish roster changes and long absences from a stable rotation. A future proposal could test whether available player combinations interact with an opponent’s rim protection or spacing. Keep minutes fixed for that comparison. No stress retuning. Defer daily tracking work under [#672](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/672) until permitted data exist. A backfill can support explicitly retrospective research. Only a receipt before the forecast cutoff can support an as-of claim.
