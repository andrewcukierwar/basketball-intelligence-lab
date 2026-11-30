# Home-court, score and time in fixed-W2 RAPM

**Keep the rolling context offset.** It improved pooled regular-season possession MSE by 33.817 versus omitting context. The improvement remained 4.773 on competitive possessions with recorded action. Joint fitting changed pooled MSE by +0.063 versus rolling context and fell short of the replacement gate.

All arms used the 730-day fit window, 8,000/8,000 penalties, and the same dated SPM priors and canonical scored keys. The ten 2023–24 and 2024–25 blocks are exposed development evidence. The opening rolling and frozen offsets matched in all three training regimes. A separate opening replay reproduced the prediction and rating digests. Both archived incumbent anchor replays were already verified under the shared input contract. On the matched cohort, rolling context reproduced #220's fixed-W2 forecasts on all 445,204 ordered possession keys with a maximum gap of 5.69e-14 points per 100. Across all 2,621 official game keys, the maximum margin gap was 1.07e-14 points. [Registered protocol](final-rapm-context-protocol.md) · [Incumbent replay pins](final-rapm-history-results.md#provenance)

## Matched possessions

The regular sample contains 418,479 possessions across 2,423 games. The playoff sample contains 26,725 possessions across 165 games. MSE uses squared points per 100 and MAE uses points per 100. The intervals use 2,000 paired full-game or Monday-week resamples. Team-game RMSE uses the same represented possessions aggregated by offensive team and game, in points.

| Pooled regular arm | Possession MSE | Possession MAE | Team-game RMSE |
| --- | ---: | ---: | ---: |
| `exclude_garbage_time__frozen_offset` | 14,261.935 | 113.7580 | 10.9441 |
| `exclude_garbage_time__joint_context` | 14,261.614 | 113.7432 | 11.2926 |
| `exclude_garbage_time__no_context` | 14,295.242 | 113.9838 | 10.5519 |
| `exclude_garbage_time__rolling_offset` | 14,261.645 | 113.7494 | 10.8803 |
| `exclude_no_action__frozen_offset` | 14,269.540 | 113.8727 | 10.9370 |
| `exclude_no_action__joint_context` | 14,268.430 | 113.8541 | 11.2877 |
| `exclude_no_action__no_context` | 14,294.938 | 114.0179 | 10.5294 |
| `exclude_no_action__rolling_offset` | 14,268.162 | 113.8625 | 10.8847 |
| `frozen_offset` | 14,261.285 | 113.7444 | 11.0057 |
| `joint_context` | 14,261.127 | 113.7261 | 11.3519 |
| `joint_context__without_margin_clipped` | 14,263.478 | 113.7497 | 10.5109 |
| `joint_context__without_offense_home` | 14,262.455 | 113.7382 | 11.3425 |
| `no_context` | 14,294.881 | 113.9827 | 10.5500 |
| `rolling_offset` | 14,261.064 | 113.7337 | 10.9470 |

| Contrast | 2023–24 MSE difference | 2024–25 MSE difference | Pooled MSE difference | Game 95% CI | Week 95% CI | Pooled MAE difference |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| Regular `exclude_garbage_time__frozen_offset` vs `exclude_garbage_time__rolling_offset` | +0.289 | +0.291 | +0.290 | [-0.207, +0.797] | [-0.209, +0.842] | +0.0086 |
| Regular `exclude_garbage_time__joint_context` vs `exclude_garbage_time__rolling_offset` | +0.062 | -0.126 | -0.031 | [-0.820, +0.798] | [-0.939, +0.936] | -0.0063 |
| Regular `exclude_garbage_time__rolling_offset` vs `exclude_garbage_time__no_context` | -35.733 | -31.437 | -33.596 | [-36.934, -30.188] | [-37.010, -30.281] | -0.2343 |
| Regular `exclude_no_action__frozen_offset` vs `exclude_no_action__rolling_offset` | +1.093 | +1.666 | +1.378 | [+0.924, +1.840] | [+0.915, +1.883] | +0.0101 |
| Regular `exclude_no_action__joint_context` vs `exclude_no_action__rolling_offset` | +0.289 | +0.247 | +0.268 | [-0.538, +1.100] | [-0.645, +1.242] | -0.0085 |
| Regular `exclude_no_action__rolling_offset` vs `exclude_no_action__no_context` | -27.420 | -26.126 | -26.776 | [-28.777, -24.580] | [-28.811, -24.841] | -0.1554 |
| Regular `frozen_offset` vs `rolling_offset` | +0.281 | +0.160 | +0.221 | [-0.253, +0.717] | [-0.254, +0.742] | +0.0107 |
| Regular `joint_context` vs `rolling_offset` | +0.133 | -0.007 | +0.063 | [-0.748, +0.921] | [-0.875, +1.043] | -0.0075 |
| Regular `joint_context__without_margin_clipped` vs `joint_context` | +2.395 | +2.306 | +2.351 | [+0.709, +3.929] | [+0.455, +4.128] | +0.0236 |
| Regular `joint_context__without_offense_home` vs `joint_context` | +1.396 | +1.258 | +1.327 | [+0.325, +2.329] | [+0.510, +2.160] | +0.0120 |
| Regular `rolling_offset` vs `no_context` | -36.272 | -31.337 | -33.817 | [-37.355, -30.231] | [-37.452, -30.287] | -0.2490 |
| Playoffs `rolling_offset` vs `no_context` | -30.210 | -25.001 | -27.523 | [-41.848, -11.600] | [-43.468, -10.503] | -0.2764 |
| Playoffs `joint_context` vs `rolling_offset` | +3.735 | +0.703 | +2.171 | [-2.084, +6.750] | [-1.483, +6.396] | +0.0040 |

## Run-outs, score state and venue

The registered four-way split separates action and no-action possessions from late-game margins of at least 20. A stratum must have 100 games and eight Monday-start weeks in both seasons for intervals. Each contribution is its paired mean MSE difference multiplied by its share of the common regular pool.

| Regular-season slice | Possessions | Rolling minus no-context MSE | Contribution to overall difference |
| --- | ---: | ---: | ---: |
| `action_competitive` | 394,748 | -4.773 | -4.502 |
| `action_garbage` | 21,819 | -16.635 | -0.867 |
| `no_action_competitive` | 1,529 | -6,241.062 | -22.803 |
| `no_action_garbage` | 383 | -6,167.586 | -5.645 |

The 1,840 period-end starts are separately recorded in the score receipt. No-action rows accounted for 0.46% of possessions and about 84% of the pooled improvement. The competitive action difference favored rolling context in both seasons (−7.131 and −2.385), with a pooled week interval of [-8.483, -1.117]. In playoffs the competitive action point estimate was +1.579 across 25,001 possessions. That split lacked the prespecified game count in both seasons.

All scored venue flags were unknown, including 886 possessions from 5 regular games with lower-trust V2 home designations. Verified-neutral and verified-nonneutral strata were unavailable. Excluding those V2 games gave a −33.858 rolling-minus-no-context MSE difference. The receipt also preserves home/away designation, late-close, cold, role exposure and source-verification slices.

## Signed context fits

The table gives the signed range over the ten canonical cutoff fits. The frozen offset keeps the first rolling vector. No-context coefficients are zero. The fit receipts include the complete vectors and training key digests for each diagnostic arm.

| Covariate | Rolling coefficient range | Joint coefficient range |
| --- | ---: | ---: |
| Home offense | +1.0828 to +1.3502 | +1.2178 to +1.4311 |
| Clipped margin | -0.1521 to -0.0576 | -0.2511 to -0.1846 |
| Period 2 | -0.7223 to +0.1155 | -0.1820 to +0.5903 |
| Period 3 | +1.1673 to +2.9609 | +1.1446 to +2.9653 |
| Period 4 | -0.5786 to +1.2792 | +0.2192 to +2.1187 |
| Overtime | -1.9164 to +3.0468 | -2.4973 to +2.1169 |
| Period end | -33.1000 to -30.5816 | -32.9518 to -30.2668 |
| Final two minutes | -4.2204 to -2.3637 | -3.8463 to -2.0206 |

The registered training sensitivities removed no-action or garbage-time rows before fitting. All variants were scored on the same canonical keys, including possessions excluded from training. The score receipt includes the exact leave-home-out and leave-margin-out contrasts.

## Independent opening player scores

The disjoint same-season regular K0 targets use zero priors, joint unpenalized context, and 2,000/4,000 penalties. The common cohort contained 927 player-seasons and 553 distinct players with at least 250 target possessions in each role. Ratings were centered within each season and role before combining offense and defense. The paired bootstrap resampled player IDs jointly across seasons.

| Centered K0 role | No context RMSE | Rolling RMSE | Joint RMSE | Joint minus rolling | Player 95% CI |
| --- | ---: | ---: | ---: | ---: | --- |
| Offense | 1.63040 | 1.62795 | 1.63123 | +0.00329 | [+0.00054, +0.00615] |
| Defense | 1.16213 | 1.17123 | 1.17855 | +0.00733 | [+0.00477, +0.01008] |
| Total | 2.11453 | 2.12568 | 2.13792 | +0.01224 | [+0.00741, +0.01716] |

All three joint-minus-rolling player intervals were above zero. The no-context arm had lower centered defense and total RMSE versus rolling, alongside its higher possession MSE. The K0 receipt retains the raw and centered scores for each opening arm.

## Pregame margin and win forecasts

All RAPM arms used earlier projected minutes, common pace and the same fixed EI calibration for a given test. The #39 team ridge retained its own mapping. The paired intervals resample full games or Monday-start weeks. The pooled #39 comparison is descriptive. For the strict 2024–25 check, the original #136 calibration and exact lineage verified at all five origins. [Calibration lineage](calibration-lineage.md)

| Calibration and cohort | Games | No context RMSE / log loss | Rolling RMSE / log loss | Joint RMSE / log loss | Team ridge RMSE / log loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| Frozen #39 regular | 2,455 | 14.266 / 0.61683 | 14.233 / 0.61487 | 14.216 / 0.61382 | 14.091 / 0.60970 |
| Frozen #39 playoffs | 166 | 16.303 / 0.63499 | 16.290 / 0.63315 | 16.275 / 0.63183 | 16.135 / 0.64426 |
| Strict #136 regular | 1,225 | 14.150 / 0.61232 | 14.148 / 0.61159 | 14.163 / 0.61146 | 14.019 / 0.60650 |
| Strict #136 playoffs | 84 | 16.418 / 0.63490 | 16.385 / 0.63515 | 16.335 / 0.63470 | 16.355 / 0.65671 |

| Joint minus rolling | RMSE difference | Game 95% CI | Week 95% CI | Log-loss difference | Game 95% CI | Week 95% CI |
| --- | ---: | --- | --- | ---: | --- | --- |
| Frozen #39 regular | -0.0165 | [-0.0330, -0.0002] | [-0.0336, +0.0008] | -0.00105 | [-0.00181, -0.00020] | [-0.00188, -0.00020] |
| Frozen #39 playoffs | -0.0153 | [-0.0722, +0.0473] | [-0.0764, +0.0456] | -0.00132 | [-0.00417, +0.00191] | [-0.00424, +0.00140] |
| Strict #136 regular | +0.0149 | [-0.0154, +0.0458] | [-0.0219, +0.0491] | -0.00013 | [-0.00153, +0.00140] | [-0.00164, +0.00124] |
| Strict #136 playoffs | -0.0500 | [-0.1494, +0.0536] | [-0.1416, +0.0423] | -0.00045 | [-0.00530, +0.00460] | [-0.00453, +0.00479] |

In the strict regular season, the recalibration intercept and slope were -0.058 and 1.050 for rolling, and -0.041 and 0.979 for joint. The strict regular-season interval upper bounds stayed below +0.10 margin RMSE and +0.003 log loss. The strict playoff log-loss upper bounds exceeded +0.003. The original #136 check covers the regular season, and the #223 protocol leaves the playoff scope implicit. The joint arm fails the possession and player gates either way.

## Dated rating stability

Each comparison uses the common set of players with at least 1,000 fitted W2 possessions in both arms. Ranges span the ten cutoff dates. Rating differences are in points per 100.

| Joint minus rolling | Mean shift | Raw RMS change | Centered RMS change | Correlation |
| --- | ---: | ---: | ---: | ---: |
| Offense | 0.0025–0.0035 | 0.0441–0.0606 | 0.0440–0.0605 | 0.9993–0.9996 |
| Defense | 0.0000–0.0011 | 0.0383–0.0557 | 0.0383–0.0557 | 0.9986–0.9992 |
| Total | 0.0027–0.0045 | 0.0766–0.1115 | 0.0765–0.1114 | 0.9987–0.9993 |

The no-context arm's centered total RMS change relative to rolling was 0.074–0.134, with correlations from 0.9974 to 0.9993. All arm-by-origin comparisons are retained in the stability receipt.

## Verdict

| Gate | Result |
| --- | --- |
| Rolling context utility overall | Passed. Both season points favored rolling, the pooled improvement exceeded 1.0, and both interval upper bounds were below zero. |
| Rolling context utility on competitive action possessions | Passed. Both season points favored rolling, with Monday-week 95% interval [−8.483, −1.117]. |
| Joint replacement possession gate | Failed. Pooled joint-minus-rolling MSE was +0.063, game and week intervals crossed zero, and the competitive action points differed in sign across seasons. |
| Joint replacement disjoint player gate | Failed. The paired centered K0 intervals for offense, defense and total had lower bounds above zero. |
| Strict game availability and guardrails | Calibration lineage verified. The regular-season guardrails passed. The playoff log-loss guardrail failed in the separate descriptive cohort. |

Keep the incumbent rolling method. Neither the joint fit nor the diagnostic variants qualify for independent confirmation on these results.

## Receipt pins

| Phase | Exact execution commit | Private receipt SHA-256 |
| --- | --- | --- |
| Fit and opening replay | `d5967851dfc749d8d6ccbccbdf22626d36006b19` | `1cc350174a83d15caa98954f6e44d2983cf235150f3c083bef59ece4d7023053` |
| Possession scores | `44021ffb04be09ec30f39bf670472334f9f01bea` | `4c0169c719c9556027e74dde5b0666a26b8f120f4bb67a2e53fada5e275aef51` |
| K0 player scores | `ceaffb5b1cd3d9eff0a66da24b4e4ac6ed00c23c` | `0b61cbe3a05007dec349b64ae72fdfce107120da13a90255c3265093439c729d` |
| Game scores | `ceaffb5b1cd3d9eff0a66da24b4e4ac6ed00c23c` | `64a7300199d9906ffc8d3f70368526cbd53bcffd8ccd7e4fd31358544c689300` |
| Rating stability | `ceaffb5b1cd3d9eff0a66da24b4e4ac6ed00c23c` | `5b4e656c37d017e5e3c487712a365858b54d2dd3dfcca609475235a053150cf3` |

All 154 context solves converged with LSQR stop code 2, including the opening replay. Peak measured fit memory was 1,598.5 MiB. The completed context trial used 156 of 160 fits and 271.04 seconds of its 30-minute budget, including the two K0 fits and scoring. The previously completed anchor replays were verified and reused. The game score receipt binds the frozen game forecasts to SHA-256 `06a333c752ffce8cfb21031f410f0cec28583205e98fb84dc16b3203b548c2e0`.
