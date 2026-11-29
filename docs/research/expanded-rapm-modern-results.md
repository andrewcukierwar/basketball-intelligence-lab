# Expanded RAPM modern holdout and final-origin diagnostics

[#168](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/168) completed the five shared origins in the [frozen protocol](expanded-rapm-target-protocol.md). Adding the registered historical seasons had no detectable effect on the modern latest-season K365 labels or their next-season conditional predictions. The older rows were outside those labels' 730-day kernels. These results use exposed-season development data. The separate [historical contrasts](expanded-rapm-historical-contrasts.md) tested the additions where they had positive kernel weight.

## Chronological fits

| Closing season | Matched 5 | Matched 10 | Expanded 15 | Conditional 16 | Latest target support for matched 10 and both expanded arms |
| --- | ---: | ---: | ---: | ---: | --- |
| 2018–19 | 223,681 | 1,275,216 | 2,319,627 | 2,526,355 | 2016, 2018 |
| 2019–20 | 418,805 | 1,470,340 | 2,514,751 | 2,721,479 | 2018, 2019 |
| 2020–21 | 619,054 | 1,670,589 | 2,715,000 | 2,921,728 | 2018, 2019, 2020 |
| 2021–22 | 842,086 | 1,893,621 | 2,938,032 | 3,144,760 | 2019, 2020, 2021 |
| 2022–23 | 1,066,123 | 2,117,658 | 3,162,069 | 3,368,797 | 2020, 2021, 2022 |

The four arms contributed 20 checkpoints that passed the provenance and label audit. All same-support latest label tables and next-season forecasts agreed to an absolute tolerance of 1e-9. The shorter matched-five window changes latest support at the 2018–19 close. The final close supplies labels for the downstream study and has no next-season score in this run.

## Paired modern development outcomes

The table shows candidate minus reference RMSE in points per 100 possessions, with paired 95% intervals from 2,000 full-game bootstrap resamples. Each score used the preceding origin and common player and possession eligibility. All forecast receipts were pinned before the score command read the corresponding outcomes. The index records MAE, cold slots and every digest.

| Evaluation | Possessions | Games | Common eligible players | Matched 10 − matched 5 | Expanded 15 − matched 10 | Conditional 16 − expanded 15 |
| --- | ---: | ---: | ---: | --- | --- | --- |
| 2019–20 | 195,124 | 1,123 | 447 | −0.008928 [−0.014097, −0.003195] | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] |
| 2020–21 | 200,249 | 1,157 | 436 | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] |
| 2021–22 | 223,032 | 1,306 | 459 | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] |
| 2022–23 | 224,037 | 1,292 | 478 | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] |
| Pooled | 842,442 | 4,878 | · | −0.002063 [−0.003371, −0.000805] | +0.000000 [+0.000000, +0.000000] | +0.000000 [+0.000000, +0.000000] |

## Final-origin reliability

Each cell gives offense / defense Spearman–Brown reliability for players with at least 250 possessions in the relevant role in each disjoint alternating game half. Every estimable arm-season cleared #169's 0.40 screening threshold in both roles. The index includes the number of pairs for each estimate. The private arm-level diagnostic receipts include exposure-band, era, verification-group and roster cuts, game-type coverage, box support and solver logs.

| Target season | Matched 5 | Matched 10 | Expanded 15 | Conditional 16 |
| --- | --- | --- | --- | --- |
| 2004–05 | · | · | 0.744 / 0.693 | 0.744 / 0.693 |
| 2005–06 | · | 0.748 / 0.689 | 0.788 / 0.731 | 0.788 / 0.731 |
| 2006–07 | · | 0.727 / 0.699 | 0.783 / 0.753 | 0.783 / 0.753 |
| 2007–08 | · | 0.728 / 0.687 | 0.760 / 0.767 | 0.760 / 0.767 |
| 2008–09 | · | · | 0.747 / 0.737 | 0.747 / 0.737 |
| 2009–10 | · | · | 0.720 / 0.711 | 0.720 / 0.711 |
| 2010–11 | · | · | 0.691 / 0.683 | 0.720 / 0.702 |
| 2012–13 | · | · | · | 0.652 / 0.589 |
| 2014–15 | · | · | 0.723 / 0.628 | 0.739 / 0.644 |
| 2015–16 | · | 0.686 / 0.545 | 0.732 / 0.605 | 0.732 / 0.605 |
| 2016–17 | · | 0.704 / 0.545 | 0.730 / 0.577 | 0.730 / 0.577 |
| 2018–19 | 0.603 / 0.594 | 0.659 / 0.620 | 0.659 / 0.620 | 0.659 / 0.620 |
| 2019–20 | 0.687 / 0.679 | 0.687 / 0.679 | 0.687 / 0.679 | 0.687 / 0.679 |
| 2020–21 | 0.724 / 0.660 | 0.724 / 0.660 | 0.724 / 0.660 | 0.724 / 0.660 |
| 2021–22 | 0.652 / 0.626 | 0.652 / 0.626 | 0.652 / 0.626 | 0.652 / 0.626 |
| 2022–23 | 0.615 / 0.574 | 0.615 / 0.574 | 0.615 / 0.574 | 0.615 / 0.574 |

The K365 retry-game check removed 76 distinct accepted games from the recovered primary seasons and 90 from the conditional set. It used the registered same-clock and free-throw-miss recovery strata, with any overlap removed once. The index includes per-season label comparisons. At the final origin all four K730 arms converged, with same-input comparisons against K365 in the index. K730 supplied no forward outcome scores.

## Replay and handoff

The recorded fit producer was `1f5a674686cb65a3f58019074a7f43ab28e1dcd0`, the modern scorer was `6977c455f5d3a522ef1d4406862e016da43b739e`, and the diagnostics runner was `0e2b4cd158a14a9a663d6d233119be9dc7c349fe`. The archived #28 contiguous inputs replayed across all five origins with their original counts and digests, including 1,066,152 rows at the final close. The matched-five final fit used 1,066,123 rows after the registered ownership exclusions. Removing all later season archives from a separate 2018–19 matched-five replay preserved the input digest, label-file digests and solver statistics. Replaying the final expanded-15 fit reproduced all label table and file digests.

The [machine-readable receipt index](expanded-rapm-modern-receipts-v1.json) pins the 20 manifests, the per-season label tables and the final-origin reliability results for #169 and #171. SHA-256 `87b3858d2a4bf21ba35364d307f49804104324e1cb73bddee343fdc2b7af03f6`. Player-level labels, forecasts, individual game keys and detailed diagnostics are private artifacts. The [#161 feature clocks](expanded-rapm-cohort.md#possession-and-feature-timing) still govern downstream appearances. Separate registrations are required for any later recovered seasons or multi-lineup fits. The experiments used the retrospective data boundary through the 2022–23 close. No individual ranking inference is made.
