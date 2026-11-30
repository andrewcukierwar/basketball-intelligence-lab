# Retrospective defensive tracking shrinkage

**Keep the box-only defensive prior.** Shrinkage improved realized regular-season possession MSE by 0.000311 versus box. For players averaging under 15 minutes, its opening defense RMSE was 0.0794 worse than box, with an upper confidence bound of +0.1412 against the +0.05 guardrail.

The registered comparison covers the four #38 evaluation seasons from 2019–20 through 2022–23. It uses the frozen #30 box offense across all arms, a matched box-defense control, matched unshrunk and exposure-shrunk tracking defenses, and descriptive recency and regular-only variants. Every arm scores the same realized lineup and opening player keys. [Registered design](defensive-tracking-shrinkage-protocol.md)

The model uses the approved retrospective tier. Tracking and box histories contain only opportunities played strictly before each prediction date. Original mirror captures do not establish contemporaneous feed availability. The early folds lack a strict official pregame calibration and have no official margin or win-loss forecast comparison. Realized team-game RMSE refers to points on represented lineups. [Tracking lineage audit](defensive-tracking-refresh-audit.md) · [Calibration lineage](calibration-lineage.md)

## Fit and coverage

The primary and regular-only fits kept all eligible training keys. The fixed pseudo-exposures were 500 partial possessions for turnovers, 500 partial possessions for attempts and 50 field-goal attempts for make rate. The descriptive recency arm used half-lives of 730, 365 and 365 days. A player with an incomplete tracking vector fell back to the exact fixed box defense. Rate, opportunity, prior and fallback evidence is pinned in the private fit bundle.

| Evaluation season | Fit cutoff | Opening | Fitted player-seasons | Linked defender-games | Eligible defender-games | Coverage |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 2019–20 | 2019-06-14 | 2019-10-22 | 447 | 23,978 | 24,084 | 99.560% |
| 2020–21 | 2020-10-12 | 2020-12-22 | 883 | 24,897 | 24,918 | 99.916% |
| 2021–22 | 2021-07-21 | 2021-10-19 | 1,342 | 27,892 | 27,927 | 99.875% |
| 2022–23 | 2022-06-17 | 2022-10-18 | 1,820 | 27,596 | 27,620 | 99.913% |

All seasons met the 98% linkage floor. The retrospective 2017–18 tracking pool lacks corresponding #28 target and #30 box parents and falls outside this comparison. The fit reproduced both #38 forecast arrays exactly on each evaluated fold.

## Possessions and realized team-game totals

The paired bootstrap uses 2,000 draws with seed 221. Possession losses use points per possession squared. Realized team-game RMSE uses points in the represented sample. The unshrunk and shrunk arms use the same matched complete training keys and fallback.

| Arm | Regular MSE | Regular team-game RMSE | Playoff MSE | Playoff team-game RMSE |
| --- | ---: | ---: | ---: | ---: |
| `box` | 1.40816293 | 11.0446 | 1.42242293 | 11.3156 |
| `box_matched` | 1.40816293 | 11.0446 | 1.42242293 | 11.3156 |
| `unshrunk` | 1.40792984 | 10.9618 | 1.42201082 | 11.2274 |
| `shrunk` | 1.40785227 | 10.9498 | 1.42196959 | 11.2175 |
| `recency` | 1.40778724 | 10.9295 | 1.42191836 | 11.2004 |
| `shrunk_regular_only` | 1.40785534 | 10.9517 | 1.42200275 | 11.2281 |

| Shrunk minus box | Possessions | MSE difference | Game 95% CI | Week 95% CI |
| --- | ---: | ---: | --- | --- |
| Regular 2019–20 | 181,335 | -0.00046027 | [-0.00059051, -0.00033488] | [-0.00059002, -0.00032067] |
| Regular 2020–21 | 186,134 | -0.00014281 | [-0.00027877, -0.00000598] | [-0.00026934, +0.00000057] |
| Regular 2021–22 | 208,789 | -0.00024900 | [-0.00034939, -0.00014690] | [-0.00038036, -0.00011994] |
| Regular 2022–23 | 209,942 | -0.00039158 | [-0.00050424, -0.00028793] | [-0.00051012, -0.00027175] |
| Regular pooled | 786,200 | -0.00031066 | [-0.00037089, -0.00024879] | [-0.00038315, -0.00024258] |
| Regular all five tracked | 776,684 | -0.00031063 | [-0.00037202, -0.00024822] | [-0.00038403, -0.00024175] |
| Regular fallback | 9,516 | -0.00031336 | [-0.00080729, +0.00014428] | [-0.00070049, +0.00003504] |
| Playoffs 2019–20 | 13,793 | -0.00049317 | [-0.00101978, -0.00001232] | [-0.00078552, +0.00013054] |
| Playoffs 2020–21 | 14,122 | -0.00041005 | [-0.00077334, -0.00003429] | [-0.00094026, -0.00004254] |
| Playoffs 2021–22 | 14,254 | -0.00067385 | [-0.00113338, -0.00024661] | [-0.00128037, -0.00019057] |
| Playoffs 2022–23 | 14,097 | -0.00023476 | [-0.00058473, +0.00014227] | [-0.00046407, +0.00011847] |
| Playoffs pooled | 56,266 | -0.00045334 | [-0.00066428, -0.00024627] | [-0.00066446, -0.00023516] |
| Playoffs all five tracked | 56,247 | -0.00045455 | [-0.00066579, -0.00024736] | [-0.00066577, -0.00023639] |
| Playoffs fallback | 19 | +0.00313379 | [+0.00022954, +0.00367834] | [+0.00022954, +0.00367834] |

Shrinking reduced regular-season realized team-game RMSE by 0.0948 points versus box, with game and week intervals of [-0.1118, -0.0774] and [-0.1164, -0.0747]. The shrunk-minus-unshrunk regular MSE difference was -0.00007757. The playoff fallback result covers 19 possessions and is descriptive.

The scorer reproduced the original pooled #38 box and tracking MSE values of 1.409115317600 and 1.408868363223 to the registered relative tolerance before opening K0 labels or computing candidate metrics.

## Opening player surrogate

The frozen #28 disjoint K0 cohort requires at least 250 target possessions in each role. Opening minutes come from the preceding eligible season. The full cohort contains 1,829 player-seasons from 681 distinct players. The paired intervals resample player IDs with all their season keys.

| Slice | Player-seasons | Distinct players | Box / unshrunk / shrunk defense RMSE | Shrunk minus box defense | Player 95% CI | Shrunk minus unshrunk defense | Player 95% CI |
| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |
| `all` | 1,829 | 681 | 0.9521 / 1.0307 / 0.9724 | +0.0203 | [+0.0017, +0.0393] | -0.0583 | [-0.0968, -0.0288] |
| `complete_tracking` | 1,544 | 581 | 0.9658 / 1.0570 / 0.9894 | +0.0237 | [+0.0024, +0.0459] | -0.0676 | [-0.1160, -0.0331] |
| `minutes_under_15` | 315 | 231 | 0.9264 / 1.3118 / 1.0058 | +0.0794 | [+0.0190, +0.1412] | -0.3060 | [-0.4734, -0.1662] |
| `minutes_15_to_under_25` | 571 | 338 | 0.9319 / 0.9606 / 0.9640 | +0.0321 | [-0.0064, +0.0705] | +0.0034 | [-0.0072, +0.0117] |
| `minutes_25_plus` | 659 | 276 | 1.0194 / 1.0061 / 1.0107 | -0.0087 | [-0.0383, +0.0233] | +0.0046 | [-0.0010, +0.0103] |
| `missing_opening_history` | 284 | 279 | 0.8536 / 0.8536 / 0.8536 | +0.0000 | [+0.0000, +0.0000] | +0.0000 | [+0.0000, +0.0000] |
| `defense_top_fifth` | 313 | 164 | 1.0789 / 1.1202 / 1.0548 | -0.0241 | [-0.0696, +0.0214] | -0.0654 | [-0.1099, -0.0283] |
| `target_exposure_250_to_999` | 432 | 324 | 0.7131 / 0.9870 / 0.7882 | +0.0751 | [+0.0325, +0.1183] | -0.1988 | [-0.3568, -0.0926] |
| `target_exposure_1000_plus` | 1,397 | 522 | 1.0147 / 1.0438 / 1.0227 | +0.0080 | [-0.0137, +0.0287] | -0.0211 | [-0.0460, -0.0051] |

| Slice | Box / unshrunk / shrunk total RMSE | Shrunk minus box total | Player 95% CI |
| --- | ---: | ---: | --- |
| `all` | 1.8375 / 1.8818 / 1.8470 | +0.0095 | [-0.0090, +0.0288] |
| `complete_tracking` | 1.8197 / 1.8727 / 1.8312 | +0.0114 | [-0.0112, +0.0339] |
| `minutes_under_15` | 1.8139 / 2.0536 / 1.8541 | +0.0402 | [-0.0258, +0.1034] |
| `defense_top_fifth` | 1.9853 / 1.9929 / 1.9571 | -0.0282 | [-0.0752, +0.0212] |

## Registered verdict

| Gate | Result |
| --- | --- |
| Pooled realized possessions versus box | Passed. −0.00031066 MSE, better than the required −0.00010, with both interval upper bounds below zero and favorable points in all four seasons. |
| Low-minute defense versus unshrunk | Passed. The shrunk estimate improved RMSE by 0.3060 on players averaging under 15 opening minutes. |
| Low-minute defense versus box | Failed. RMSE increased by 0.0794, with player 95% CI [+0.0190, +0.1412]. The upper bound exceeded +0.05. |
| Linkage and low-minute coverage | Passed. All four seasons exceeded 98% linked defender-games, and the low-minute cohort contained 231 distinct players against the 100-player floor. |

**Retain box defense.** Shrinkage preserved the realized-lineup gain and reduced the low-minute damage from raw tracking. The remaining low-minute deterioration against box blocks advancement. The recency and regular-only arms were descriptive. Modern inference requires separately eligible tracking.

## Receipt pins

| Phase | Exact execution commit | Private receipt SHA-256 |
| --- | --- | --- |
| #38 reference | Frozen archive | `236795ae5b296215d3233de9ee61b94c9828798e86d4a596c9caa8fe620b5962` |
| Fit and forecast | `7a972d890558a3c8373951b73c4bf9d931f2adb9` | `a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8` |
| Scores | `d3c52b1a07ff9effb9a01b343e6335ef60ee07c8` | `cedd9a91eafe46ba9d23919ccf7fb1d420d6e70a8c20944b47539152f393b31b` |

The final fit and scoring took 45.45 and 6.19 seconds. Peak fit RSS was 1,038.8 MiB. The first fit took 46.67 seconds and the scorer refused its object-typed game keys before reading outcomes. The fresh replay normalized those keys and exactly preserved all six forecast arms.
