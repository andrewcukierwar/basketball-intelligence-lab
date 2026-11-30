# Career-decayed final RAPM

**Retain fixed W2.** The selected career model reduced pooled regular-season possession MSE by 1.435 against W2. Its 0.050 improvement against the five-year model with matching decay and penalties fell short of the registered 1.0-point MSE threshold, and both paired intervals included zero.

The registered trial compared the incumbent 730-day W2 fit with longer unweighted windows and weighted career history. It held the pre-possession context and dated priors fixed. Both scored seasons, 2023–24 and 2024–25, were previously examined in this project. This is development evidence under [the frozen protocol](final-rapm-history-protocol.md).

## Frozen tuning

The seven windows and seven split penalties produced 392 fits over eight 2021–22 and 2022–23 blocks and 418,718 scored possessions. Among the career windows, the 365-day half-life with 4,000/4,000 offense and defense penalties won inner selection. The W2 search retained the incumbent penalties of 8,000/8,000.

| Window | Offense and defense penalties | Pooled inner MSE |
| --- | --- | ---: |
| W2 | 8,000 / 8,000 | 14,078.522 |
| W3 | 8,000 / 8,000 | 14,078.705 |
| W5 | 8,000 / 8,000 | 14,079.149 |
| W5-H365 | 4,000 / 4,000 | 14,078.670 |
| W5-H730 | 4,000 / 8,000 | 14,078.688 |
| CAREER-H365 | 4,000 / 4,000 | 14,078.715 |
| CAREER-H730 | 4,000 / 4,000 | 14,079.127 |

## Provenance

The archived W2 replay matched all 445,204 #36 possessions to within 2.85e-14 points per 100 and all 2,621 #39 games to within 2.29e-6 margin points for EI and 5.00e-7 for the team-only ridge. The capacity preflight fit both career windows on the largest registered origin, 3,593,488 rows, using generated responses and priors. Peak RSS was 3,657 MiB.

| Phase | Exact execution commit | Private receipt SHA-256 |
| --- | --- | --- |
| Capacity preflight | `9a4b64454a4e3fd35248c3df7d5c1a0cb914877e` | `54298886e49549a438007058318195b98c447f187ae2ef347a40dc2c9a71eed7` |
| #36 incumbent replay | `ecf0ec18dc3058c32634dd6ccf26361feb54e35f` | `131cab546132ef4da6277a5725daaba2c9b04fb950e5d9fbfb49c7855c253cac` |
| #39 incumbent replay | `19547fb2ee3c80cd245b3ca5c92943d4a9c4b54a` | `3198e74f176494700b80fc390522f3c40dabc3a01f56b82fa09d163431129d69` |
| Inner fit and selection | `5e21d7347cbabf19965ef066c2348957c2edaaea` | `569f2e833946c2c49607b55f8752c83d8f027ef85288f790fd8133df8907d7a0` |
| Outer fit and opening replay | `7b56909d7d07e140635f5733ba368c353ecc6e94` | `85f5b617b43e31d1745fde3447b9c49d8945fc2690bc946d06303f4b4987a473` |

The run froze 30 forecast sets across 10 consecutive origins and three history cohorts. The 2023–24 opening replay reproduced the predictions and every rating artifact byte for byte. All 500 candidate and control solves, including the replay and 392 inner fits, converged with LSQR stop code 2 in 15–47 iterations. The fit stages and preflights used 522 solves and 21.44 minutes. Peak measured fit RSS was 3,823 MiB. The prespecified limits were 600 solves, 60 minutes and 6,144 MiB.

## Possession forecasts

The regular-season comparison covers 418,479 possessions across 2,423 games. The playoff comparison covers 26,725 possessions across 165 games. MSE uses squared points per 100 and MAE uses points per 100. Paired 95% intervals use 2,000 resamples of whole games or Monday-start weeks. Negative differences favor the career arm.

| Arm | Regular MSE | Regular MAE | Playoff MSE | Playoff MAE |
| --- | ---: | ---: | ---: | ---: |
| W2-fixed | 14,261.064 | 113.7337 | 14,148.862 | 113.4638 |
| W2-tuned | 14,261.064 | 113.7337 | 14,148.862 | 113.4638 |
| W3 | 14,261.264 | 113.7023 | 14,149.998 | 113.4623 |
| W5 | 14,261.087 | 113.6732 | 14,152.181 | 113.4479 |
| W5-H365 | 14,259.679 | 113.6965 | 14,150.507 | 113.4650 |
| W5-H730 | 14,260.478 | 113.6880 | 14,153.181 | 113.4800 |
| CAREER-H365 | 14,259.629 | 113.6927 | 14,150.246 | 113.4626 |
| CAREER-H730 | 14,259.523 | 113.6575 | 14,150.661 | 113.4473 |
| same-penalty-W5 | 14,259.679 | 113.6965 | 14,150.507 | 113.4650 |
| scaled-W5 | 14,259.657 | 113.6954 | 14,150.567 | 113.4647 |
| hybrid-O365-D730 | 14,258.732 | 113.7077 | 14,152.910 | 113.4764 |
| hybrid-O730-D365 | 14,258.924 | 113.6946 | 14,152.206 | 113.4715 |
| regular_19_history | 14,259.631 | 113.6925 | 14,150.244 | 113.4626 |
| conditional_16 | 14,259.630 | 113.6926 | 14,150.244 | 113.4626 |

### Selected career differences

| Comparison | 2023–24 MSE | 2024–25 MSE | Pooled MSE | Game 95% CI | Week 95% CI | Pooled MAE |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| Regular vs W2-fixed | -0.729 | -2.149 | -1.435 | [-2.156, -0.714] | [-2.155, -0.770] | -0.0410 |
| Regular vs same-penalty-W5 | -0.031 | -0.069 | -0.050 | [-0.119, +0.015] | [-0.125, +0.023] | -0.0038 |
| Regular vs scaled-W5 | -0.018 | -0.040 | -0.029 | [-0.104, +0.040] | [-0.111, +0.050] | -0.0027 |
| Regular vs W5 | -2.215 | -0.693 | -1.458 | [-2.501, -0.466] | [-2.485, -0.436] | +0.0194 |
| Playoffs vs W2-fixed | +0.045 | +2.641 | +1.384 | [-1.316, +4.116] | [-2.026, +4.546] | -0.0012 |
| Playoffs vs same-penalty-W5 | -0.206 | -0.313 | -0.261 | [-0.492, -0.032] | [-0.482, -0.052] | -0.0024 |

Regular-season MAE versus W2 changed by -0.0410 with game and week intervals of [-0.0442, -0.0378] and [-0.0462, -0.0357]. Fixed and tuned W2 gave identical scores. The selected career arm beat the separately tuned unweighted W5, and both history extensions changed pooled regular-season MSE by less than 0.003 relative to the primary career fit. The hybrid arms are descriptive. The outer results did not change the frozen single-clock selection.

## Opening player diagnostic

The same-season regular-only K0 surrogate used unit weights, zero priors, joint unpenalized context, and 2,000/4,000 offense and defense penalties. The two fits scored 927 player-seasons spanning 553 distinct players who had at least 250 eligible possessions in each role. Ratings and K0 labels were centered by role within each season. Paired intervals resampled player IDs across seasons.

| Centered role | Fixed W2 RMSE | Career RMSE | Difference | Player 95% CI |
| --- | ---: | ---: | ---: | --- |
| Offense | 1.62795 | 1.62704 | -0.00091 | [-0.01688, +0.01443] |
| Defense | 1.17123 | 1.17124 | +0.00002 | [-0.01425, +0.01374] |
| Total | 2.12568 | 2.11413 | -0.01154 | [-0.03016, +0.00807] |

The 2023–24 and 2024–25 cohorts contained 453 and 474 players. Their centered total RMSE differences were −0.0215 and −0.0009. Each pooled role interval included zero, so the player degradation gate passed.

Before centering, pooled total RMSE was 2.1305 for W2 and 2.1173 for career. Mean total error was −0.1327 for W2 and −0.0949 for career. Raw-level scores are descriptive.

## Pregame margin and win forecasts

The descriptive comparison uses the fixed #39 calibration, pregame minutes and pace. The strict comparison uses the pinned #136 mapping fit at the July 1, 2024 cutoff and verified against its registered parents at all five 2024–25 origins. The #39 daily team-only ridge uses its own calibration in both comparisons. The pregame forecasts were frozen before the official margin join. [Calibration lineage](calibration-lineage.md)

| Calibration and cohort | Games | Fixed W2 RMSE / log loss | Career RMSE / log loss | Team ridge RMSE / log loss |
| --- | ---: | ---: | ---: | ---: |
| Frozen #39 regular pooled | 2,455 | 14.233 / 0.61487 | 14.157 / 0.61161 | 14.091 / 0.60970 |
| Frozen #39 2023–24 regular | 1,230 | 14.303 / 0.61713 | 14.215 / 0.61218 | 14.155 / 0.61287 |
| Frozen #39 2024–25 regular | 1,225 | 14.162 / 0.61259 | 14.099 / 0.61103 | 14.027 / 0.60651 |
| Frozen #39 playoffs pooled | 166 | 16.290 / 0.63315 | 16.309 / 0.63555 | 16.135 / 0.64426 |
| Strict #136 2024–25 regular | 1,225 | 14.148 / 0.61159 | 14.116 / 0.61076 | 14.019 / 0.60650 |
| Strict #136 2024–25 playoffs | 84 | 16.385 / 0.63515 | 16.491 / 0.64360 | 16.355 / 0.65671 |

| Career minus fixed W2 | Margin RMSE difference | Game 95% CI | Week 95% CI | Log-loss difference | Game 95% CI | Week 95% CI |
| --- | ---: | --- | --- | ---: | --- | --- |
| Frozen #39 regular pooled | -0.0758 | [-0.1147, -0.0375] | [-0.1172, -0.0347] | -0.00326 | [-0.00531, -0.00116] | [-0.00524, -0.00131] |
| Frozen #39 playoffs pooled | +0.0187 | [-0.0604, +0.0963] | [-0.0436, +0.0793] | +0.00240 | [-0.00198, +0.00688] | [-0.00196, +0.00638] |
| Strict #136 2024–25 regular | -0.0322 | [-0.0883, +0.0243] | [-0.0935, +0.0261] | -0.00084 | [-0.00374, +0.00216] | [-0.00366, +0.00203] |
| Strict #136 2024–25 playoffs | +0.1068 | [-0.0194, +0.2254] | [+0.0405, +0.1913] | +0.00845 | [+0.00130, +0.01564] | [+0.00502, +0.01177] |

In the strict regular-season comparison, the career recalibration intercept and slope were −0.045 and 0.977. W2 was −0.058 and 1.050, and the team ridge was −0.093 and 1.155. The strict game and week interval upper bounds were below +0.10 RMSE and +0.003 log loss against W2. In the separate 84-game playoff sample the upper bounds exceeded both margins, and the two log-loss intervals favored W2. The strict regular-season comparison with the team ridge was +0.0968 RMSE and +0.00426 log loss for career. Both game and week intervals included zero for both metrics.

## Historical support and score slices

The selected career half-life puts 1.38%–2.60% of primary weight on rows older than five years. Every origin passed the 1% breadth support floor. The receipts record weights for each season and competition type at each origin. Earlier recovered history includes source and retry strata recorded in the input registration. [Expanded cohort input registration](expanded-rapm-cohort-v1.json)

| Fit cohort | Oldest season start | Missing season starts | Training rows across origins | Weight older than W5 | Median weighted offense / defense exposure across origins |
| --- | ---: | --- | ---: | ---: | --- |
| Primary | 2004 | 2011, 2012, 2013, 2017 | 3,162,069–3,593,488 | 1.38%–2.60% | 9.25–13.70 / 9.30–13.48 |
| Conditional 16 | 2004 | 2011, 2013, 2017 | 3,368,797–3,800,216 | 1.43%–2.61% | 8.31–12.41 / 8.31–12.13 |
| Regular 19 history | 2002 | 2012, 2017 | 3,893,096–4,324,515 | 1.49%–2.63% | 4.95–7.91 / 4.99–7.82 |

Both history extensions have lower median weighted exposure among players with positive exposure. Reconstructed historical weights match each fit receipt. Kish effective rows range from 602,208 to 645,178 in the primary career fits.

The following descriptive slices use the selected career fit's pre-cutoff player-role exposure and the cutoff's eligible rating roster. A cold player is outside that roster and receives the declared cold prior. The offense and defense slices can overlap.

| Regular-season slice | Possessions | Career minus W2 MSE |
| --- | ---: | ---: |
| Offense with a cold player | 34,019 | −6.086 |
| Offense without a cold player | 384,460 | −1.024 |
| Defense with a cold player | 34,017 | −2.271 |
| Defense without a cold player | 384,462 | −1.361 |
| Any offensive player below 250 fit possessions in role | 67,843 | −4.017 |
| All offensive players at 250 or above | 350,636 | −0.936 |
| Any defensive player below 250 fit possessions in role | 68,088 | −2.209 |
| All defensive players at 250 or above | 350,391 | −1.285 |

The modern scored possessions include zero rows in the examined missing-source and retry strata, and the playoffs include zero rows with a cold player. Dated age metadata was unavailable in the registered inputs, so age effects remain unmeasured.

## Registered advancement gates

| Gate | Result | Evidence |
| --- | --- | --- |
| Practical possession improvement against fixed W2 | Passed | −1.435 pooled MSE, both seasons improved and both interval upper bounds below zero. |
| Practical possession improvement against W5 at the same penalties and decay | Failed | −0.050 pooled MSE against the required −1.0 or better. Both season points favored career and both pooled intervals included zero. |
| Competing W2 and W5 tuning controls | Passed | Tuned W2 reproduced fixed W2, and tuned W5 had higher pooled MSE than career. |
| Strict calibration chronology | Passed | The exact #136 lineage verified at all five 2024–25 origins. |
| Strict game guardrails | Regular season passed, playoffs failed | Both clustered regular-season upper bounds were below +0.10 RMSE and +0.003 log loss. Both playoff upper bounds exceeded the margins. The original #136 check covers the regular season. The history protocol leaves the guardrail's playoff scope implicit, so including playoffs gives an additional reason to withhold the candidate. |
| Disjoint opening player diagnostic | Passed | All three paired centered RMSE intervals included zero. |

Both evaluation seasons are exposed development evidence. Fixed W2 remains the incumbent. This career candidate did not qualify for the separate confirmation in #226.

## Scoring receipt pins

| Phase | Exact execution commit | Private receipt SHA-256 |
| --- | --- | --- |
| Possessions | `a8f29c1d4e7f074bc8f391303a3a50c51f90b80b` | `f6d7b0752d16f7a0f55642ce249ae84fcd22dbeb057e52f58defeec4277c4b54` |
| K0 players | `a8f29c1d4e7f074bc8f391303a3a50c51f90b80b` | `63af3b7bee5ec9992fc577f6c34406f97aa3d9b537a8dafebf73a8a638e8f2c7` |
| Game forecasts and scores | `a71123875c8c7959587f49dc2e01f0211a9f5259` | `8b64b778a4d4e58095d4ba78c6532e5ac46c24e659c7d8d35e77337a8429c83a` |
| Historical support and slices | `8acb891d2ce70aff88887405a06d5007425d4a5c` | `d3d22ac5f20f87a35ff8dd1954dae8af9a6a1713ab52ae588914ed38c7d171c1` |

The complete run used 524 of the 600 permitted solves and 1,490.35 seconds of the 3,600-second budget, including preflights, fit, replay and scoring. The game score receipt binds the private forecast SHA-256 `8652b1ad04e2c33722eafa9675d1ddc8ca06cf67353011031be5a4d9b42176ba`.
