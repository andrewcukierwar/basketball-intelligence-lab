# PIPM chronological validation (#332)

This is the preregistered validation of [spec §7](pipm-methodology.md#7-preregistered-evaluation-for-332), run on the M11 harness. The ratings are [pipm-rating-v2](pipm-rating.md). The freeze record is [pipm-freeze-v1.json](pipm-freeze-v1.json), merged at `94f426e` before any 2023+ outcome was scored. The machine-readable results are in [pipm-validation-v1.json](pipm-validation-v1.json).

**Evidence class.** Every result is **Experimental**:
- Gold 2023–25 was previously inspected, and Silver 2025–26 is development-exposed (ADR-0051).
- `pipm-classic` uses external 2018 constants fit on overlapping pre-2018 seasons. None of those seasons overlaps 2023–26.
- `pipm-refit` uses dated parents fit on #28 labels closing in 2022 or earlier.
- Nothing was selected on any fold, and no PIPM, LEBRON or EPM output was fit.

## Design

| Item | Value |
| --- | --- |
| Arms | The 13 arms in [pipm-rating.md](pipm-rating.md#arms). `pipm-classic` is the documented reference, and `pipm-refit` is the second primary arm. |
| Snapshot for a date | As-of rows at the latest cutoff on or before the date, using games strictly before that cutoff, plus the arm's prior-season carry for every other player (**Original**). Opening day is carry only. The one date without canonical games (2024-12-09) reuses the previous cutoff. `classic_nocarry` gives classic's carried players the replacement level. |
| Native predictor (primary) | level + ΣO − ΣD, per 100 possessions. The level is M11's lag-1 LEBRON v2 `classic_A` `recent:30` head. There is no context term. Players with no rating get (−1.7, −0.3). This is the same form as LEBRON's native head, so `structural_vs_lebron` differs only in player ratings. |
| Shared M11 views (secondary) | `bil.evaluation.m11_run.run` on canonical exports. Possessions are scored as the shared context head plus mean-centered signals. Game metrics use daily margin heads fit on 2021–23. |
| Scored | DARKO's exact possessions and games. Gold: 418,479 possessions in 2,423 games (36,367 in days 0–14). Silver: 210,318 in 1,221 games (18,708 in days 0–14). |
| Decision rule | An arm improves only if the game-clustered 95% interval (2,000 resamples, seed 2023) of the paired possession-MSE difference lies entirely below 0. |
| Run | Native: 22 s, 1.9 GB peak. Shared: 87 s, 2.3 GB peak. |

## Primary result: native view, Gold 2023–25

Possession MSE, where lower is better. Differences are arm − reference, with game-clustered 95% intervals.

| Model | All | Days 0–14 | After day 14 |
| --- | --- | --- | --- |
| `darko_dpm` (native head includes context) | 14,256.19 | 14,165.26 | 14,264.84 |
| `ei_daily` (native head includes context) | 14,257.77 | 14,170.93 | 14,266.03 |
| `lebron` (lag-1) | 14,292.81 | 14,213.49 | 14,300.36 |
| **`pipm-classic`** | **14,298.88** | **14,277.74** | **14,300.89** |
| `pipm-refit` | 14,300.79 | 14,278.73 | 14,302.89 |

| Pair | All | Days 0–14 | After day 14 |
| --- | --- | --- | --- |
| `pipm-classic` − `lebron` | **+6.07 [+2.85, +9.43] worse** | **+64.25 [+40.23, +89.90] worse** | +0.54 [−2.19, +3.15] |
| `pipm-refit` − `lebron` | **+7.99 [+4.59, +11.50] worse** | **+65.24 worse** | +2.54 [−0.30, +5.34] |
| `pipm-classic` − `lebron_native` (same-day) | **+5.50 worse** | **+53.45 worse** | +0.94 |
| `pipm-refit` − `pipm-classic` | **+1.91 [+0.14, +3.49] worse** | +0.99 [−4.36, +6.43] | **+2.00 worse** |

`pipm-classic` is worse than LEBRON v2 in Gold and Silver: Silver adds +8.75 [+4.02, +13.80]. Almost all of the Gold deficit comes from the first 15 days. After day 14 the Gold difference is inconclusive, and PIPM is worse by +4.40 [+0.66, +8.36] in Silver. Refit's dated coefficients do not help.

DARKO and EI have native heads with a fitted context term, so their native MSE is shown without a verdict. Their paired comparisons are in the shared views below.

## Ablations against `pipm-classic` (native view)

These are possession-MSE differences, ablation − `classic`. A positive value means `classic`'s choice beats the alternative, and a negative value is a negative ablation for `classic`. The final re-centering row is the exception: it is `T-off` centered − `T-off`, so a negative value means centering helps. Bold marks a game-clustered interval that excludes 0.

| Ablation | Gold, all | Gold, days 0–14 | Silver, all |
| --- | --- | --- | --- |
| Luck adjustment off (`raw`) | **+3.51 [+2.39, +4.63]** | **+3.11** | **+2.29** |
| Box only | **+9.45 [+7.37, +11.49]** | **+6.33** | **+10.71** |
| Plus-minus only | **+4.61 [+2.34, +6.66]** | +1.89 | **+6.11** |
| No first shrinkage | **+11.05 [+9.05, +13.12]** | **+12.13** | **+8.52** |
| No carry | **+2.00 [+0.37, +3.58]** | +10.96 [−1.35, +24.01] | **+3.00** |
| Box re-centering | −0.55 [−1.22, +0.12] | −0.95 | **−1.07 [−2.05, −0.05]** |
| Team rule `T-sos` | **−2.97 [−5.01, −0.94]** | **−29.25** | **−3.37** |
| Team rule `T-luck` | **−3.02 [−5.73, −0.50]** | **−39.31** | −0.53 |
| Team rule `T-pad` | **−9.15 [−11.41, −7.05]** | **−72.56** | **−8.41** |
| No team adjustment (`T-off`) | **+13.57 [+8.40, +18.58]** | **−55.58** | +5.70 [−1.07, +12.37] |
| Final re-centering (`T-off` centered − `T-off`) | **−22.47 [−26.68, −18.30]** | **−20.61** | **−14.36** |

## Falsification (spec §7)

- **Full PIPM against box only, overall.**
  - Full PIPM beats box only in Gold and Silver overall, and plus-minus only is also worse there.
  - The early slices are weaker. Plus-minus only is inconclusive in Gold days 0–14 (+1.89 [−4.96, +8.80]), and box only is inconclusive in Silver days 0–14 (+3.09 [−5.42, +11.62]).
- **The luck adjustment improves possession MSE overall** in Gold and Silver, which matches #330's stability result. It is inconclusive in Silver days 0–14 (+1.66 [−1.94, +5.47]).
- **The team adjustment worsens early-season possession MSE (registered `team_off` pair, reported directly).**
  - In days 0–14, removing it improves MSE: Gold −55.58 [−83.27, −28.58] and Silver −54.50 [−90.03, −19.41].
  - Overall, `T-raw` beats no adjustment in Gold (+13.57 [+8.40, +18.58]) and is inconclusive in Silver (+5.70 [−1.07, +12.37]).
- **Descriptive reading, not registered and without intervals.**
  - `T-off` with final re-centering has lower MSE than `T-raw` in every slice, for example 14,289.97 against 14,298.88 in Gold.
  - The shared views center every snapshot, and there `T-off` also has lower MSE than `T-raw`: 14,272.36 against 14,283.42 on possessions and 14.02 against 14.36 on projected margin RMSE.
  - One reading is that `T-raw`'s overall benefit comes from re-centering the 2018 intercepts against the 2023–26 offensive drift (+1.07 to +1.16 per 100, #331), rather than from its per-player shifts. This is an interpretation, not a tested result.
- **`T-pad`, the preregistered early-season rule, beats `T-raw` in every slice.**
  - In Gold it is −72.56 in days 0–14 and −3.11 after day 14, and it is also better in Silver.
  - Descriptively, `T-pad`'s Gold MSE (14,289.73) is below `lebron`'s (14,292.81). That is not a registered pair.
  - `pipm-classic` stays the documented reference (project plan rule 3).
- **Other negative ablations.** Box re-centering helps in Silver (−1.07 [−2.05, −0.05]) and is inconclusive in Gold. `T-sos` and `T-luck` beat `T-raw` in Gold overall.
- **Drift.** The #331 drift check triggered, as was already reported. The re-centering and `refit` arms answer it as preregistered, and refit does not improve prediction.

## Shared M11 views (secondary)

Projected-minutes game metrics use daily margin heads fit on 2021–23. Possession MSE is context-matched. The harness pairs each model only with `team_daily`, `darko_dpm`, `ei_daily` and `hca`, so there is no paired PIPM–LEBRON comparison in these views.

| Model | Gold possession MSE | Gold margin RMSE | Gold log loss | Silver possession MSE | Silver margin RMSE | Silver log loss |
| --- | --- | --- | --- | --- | --- | --- |
| `ei_daily` | 14,259.29 | 14.086 | 0.6078 | 14,285.35 | 14.753 | 0.6111 |
| `lebron` | 14,263.13 | 14.055 | 0.6086 | 14,286.07 | 14.674 | 0.6032 |
| `darko_dpm` | 14,267.50 | 14.061 | 0.6075 | 14,290.49 | 14.729 | 0.6073 |
| `pipm-refit` | 14,269.64 | 14.450 | 0.6283 | 14,294.92 | 15.082 | 0.6198 |
| `pipm-classic_toff` | 14,272.36 | 14.021 | 0.6044 | 14,289.09 | 14.558 | 0.5997 |
| `openrapm` | 14,274.46 | 14.010 | 0.6065 | 14,293.43 | 14.433 | 0.5870 |
| `pipm-classic_tpad` | 14,274.61 | 14.031 | 0.6072 | 14,291.14 | 14.655 | 0.6040 |
| `team_daily` | 14,277.64 | 14.091 | 0.6097 | 14,303.83 | 14.544 | 0.5948 |
| `pipm-classic` (reference) | 14,283.42 | 14.360 | 0.6244 | 14,299.29 | 14.990 | 0.6160 |
| `hca` | 14,293.65 | 15.735 | 0.6897 | 14,321.57 | 16.430 | 0.6873 |

**Paired comparisons for `pipm-classic`:**
- Gold possessions: worse than DARKO (**+15.93**) and EI (**+24.13**), inconclusive against `team_daily` (+5.79 [−0.69, +12.49]), and better than `hca` (**−10.22**).
- Gold projected game margin RMSE: worse than `team_daily` (**+0.27 [+0.15, +0.39]**), with log loss also worse.
- Silver: the same pattern for `pipm-classic`.
- `pipm-refit` beats `team_daily` on possessions (Gold **−7.99**, Silver **−8.91**) but not on games.
- `T-pad` and `T-off` on games, projected view:
  - In Gold, every interval against `team_daily`, DARKO and EI is inconclusive.
  - In Silver, `T-off` beats DARKO (margin RMSE **−0.171 [−0.273, −0.067]**, log loss **−0.0076**) and also beats EI.
  - In Silver, `T-pad`'s log loss is worse than `team_daily`'s (**+0.0092 [+0.0012, +0.0183]**) but better than EI's (**−0.0071 [−0.0136, −0.0003]**).
- Calibration bins are in the shared `benchmark.json` but are not summarized here.

**Playoffs, held at the last regular-season day.** `pipm-classic` and `T-pad` are worse than `team_daily` on possessions (`classic` **+73.5** in Gold and **+90.0** in Silver). `pipm-refit` is inconclusive in Gold (+18.4 [−3.8, +42.1]) and worse in Silver (**+34.7**). Gold game intervals against `team_daily` are inconclusive. Against other references, a few Gold intervals exclude 0 (see the JSON). In Silver, every PIPM arm has worse projected margin RMSE than `team_daily`: `classic` **+1.00 [+0.32, +1.69]**, `refit` **+0.85**, `T-pad` **+0.99** and `T-off` **+0.86**.

## Stability (secondary)

**Next-season independent RAPM** (M11's end-of-season snapshots, Pearson r of total ratings):

| Model | 2023 → 2024 | 2024 → 2025 |
| --- | --- | --- |
| `pipm-refit` | 0.486 | 0.463 |
| `classic_toff` | 0.475 | 0.483 |
| `classic_toff_centered` | 0.474 | 0.483 |
| `classic_boxcenter` | 0.463 | 0.480 |
| `pipm-classic` | 0.461 | 0.466 |
| `classic_nocarry` | 0.460 | 0.469 |
| `classic_tsos` | 0.459 | 0.464 |
| `classic_tpad` | 0.456 | 0.462 |
| `classic_raw` | 0.455 | 0.458 |
| `classic_pm` | 0.452 | 0.443 |
| `darko_dpm` | 0.445 | 0.422 |
| `classic_tluck` | 0.438 | 0.435 |
| `classic_noshrink` | 0.434 | 0.459 |
| `ei_daily` | 0.423 | 0.422 |
| `openrapm` | 0.416 | 0.405 |
| `lebron` | 0.411 | 0.446 |
| `classic_box` | 0.398 | 0.389 |

- In both years, most PIPM arms correlate with next-season RAPM more than every non-PIPM comparator does.
- The arms without the team adjustment (`T-off`, centered or not) score higher than `pipm-classic`, so the team adjustment does not help this target.
- These are point estimates without intervals.

**Year-to-year r, seasons N to N+1, players with at least 500 MP in both.** Columns are labeled by the later season N+1. The 2005–22 mean covers 12 pairs for `classic` and `classic_raw` and 10 for `refit`, which has no rating before 2006. Pairs that touch a box-log gap season are skipped.

| Arm | Season clock, mean of pairs ending 2005–22 | Season clock, pairs ending 2023 / 2024 / 2025 | Final as-of cutoff, mean of pairs ending 2005–22 | Final as-of cutoff, pairs ending 2023 / 2024 / 2025 |
| --- | --- | --- | --- | --- |
| `classic` | 0.633 | 0.676 / 0.695 / 0.647 | 0.730 | 0.763 / 0.788 / 0.760 |
| `classic_raw` | 0.588 | 0.626 / 0.646 / 0.607 | 0.695 | 0.726 / 0.749 / 0.730 |
| `refit` | 0.621 | 0.626 / 0.636 / 0.603 | 0.711 | 0.717 / 0.728 / 0.706 |

- The luck adjustment raises stability on both clocks, which repeats #330's component result for the full rating.
- The as-of clock looks more stable only mechanically: its second regression shrinks toward the previous season's rating (carry), while the season clock shrinks toward replacement.
- The component split-half and drift checks are not rescored; see [pipm-onoff.md](pipm-onoff.md) and [pipm-rating.md](pipm-rating.md).

## Gaps report

| Gap | Effect | Status |
| --- | --- | --- |
| The native level is borrowed from LEBRON (`recent:30`), and the native view has no context or home-court term | Native PIPM and LEBRON are comparable. DARKO and EI native heads are not. | By design (§7). DARKO and EI verdicts come from the shared views. |
| `T-raw` imposes unshrunk team ratings after a few games | +64 possession MSE against LEBRON in days 0–14 | Reported. `T-pad` is the preregistered fix. Not adopted, because `pipm-classic` stays documented. |
| The 2018 intercepts and `T-raw` absorb a +1.1 per 100 offensive drift | Uncentered `T-off` loses, and centered `T-off` beats `T-raw` | Reported. Not a registered pair. |
| Shared game views load the canonical export cold prior of 0, not PIPM's −2.0 | Rookie-heavy games are scored with a neutral PIPM | Known deviation in the freeze record |
| `classic_nocarry` snapshots carry replacement rows for classic's whole carry universe | Shifts the centering mean in the shared matched views. The native view is unaffected. | Known deviation in the freeze record |
| 2024-12-09 has no canonical rows | That date reuses the previous cutoff, at most one game day stale | Documented in the freeze record |
| `lebron-2026` is not in the M11 cache | No PIPM-versus-`lebron-2026` pair | Not scored |
| Published PIPM captured after the freeze (#333): one primary 2017–18 table and a secondary copy to 2017–18; no 2018–19 or later | No agreement diagnostic has run yet. None can cover the 2023–26 evaluation seasons, and overlap with BIL's descriptive seasons is 2004–05 to 2017–18 (Inferred) | Agreement diagnostic is a follow-up. Agreement is not evidence of accuracy (rule 5). |
| Refit's ratings have about 1.4–1.6× smaller spread than classic's | Refit does not improve on classic | Reported. Not tuned. |
| Box-log gaps (2003, 2011, 2013, 2017) | Year-to-year pairs skip those seasons | Documented |

## Reproduce

```sh
uv run python -m bil.models.pipm.validation score --output <dir>/native   # checks the freeze first
uv run python -m bil.models.pipm.validation shared --exports <dir>/native --output <dir>/shared
uv run python -m bil.models.pipm.report --run <dir> --output docs/research/pipm-validation-v1.json
```

The defaults read `data/processed/pipm-rating-v2` and the M11 rating cache at `data/processed/m11/issue-347-four-model-v1/rating-cache`. The `data/processed/pipm-validation-v1` build is private.
