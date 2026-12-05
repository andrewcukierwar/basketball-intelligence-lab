# LEBRON chronological validation (#318)

This runs the preregistered evaluation in [spec §7](lebron-methodology.md#7-preregistered-evaluation-for-318) for both LEBRON reference configurations, using DARKO's harness, possessions and games. The code is `bil.models.lebron.validation` (scoring) and `bil.models.lebron.agreement` (the post-freeze agreement diagnostic). The machine-readable outputs are [lebron-validation-v1.json](lebron-validation-v1.json) and [lebron-agreement-v1.json](lebron-agreement-v1.json). Deviations from the preregistration, and design choices a reader needs, are in [lebron-validation-gaps.md](lebron-validation-gaps.md).

**Evidence class.** Every number here is **Experimental**. The arms, ablations and metrics are preregistered (§7). The next-season label and the zero-prior λ selection are **Original** (gaps report).

**Order of operations.**

1. The freeze record, [lebron-freeze.json](lebron-freeze.json), was committed at `96a711e`. It holds the code and input hashes, every selected parameter, the zero-prior λ, the calibration heads, the development checks and a crosscheck against the published #317 as-of ratings (max difference 5e-9 over 5,657 player-games).
2. `evaluate` refused to run until that file was committed. It reran DARKO and checked it against the archived run (`darko/m9_dpm_validation_v2.json`, matched), and checked the freeze against the code and inputs again before scoring 2023+. The 20 frozen dependency files were byte-identical to the freeze's `code_sha256` (recorded in the results). The scored run started 2026-12-04 18:54 and finished 21:48. An earlier attempt was interrupted by a restart before writing any checkpoint.
3. Published LEBRON values were first read at about 12:31 on 2026-12-04 (§6). That was after the freeze commit (12:29) and before the scored run started (18:54). They cannot have affected the results: every λ, arm, constant, head and input was fixed in the freeze, and `evaluate` refuses to run if any frozen hash differs.

No selection used 2023+ outcomes, EPM, or published LEBRON.

## Setup

| Item | Value |
| --- | --- |
| Primary arms | `classic_A` and `2026_A`: strict as-of daily ratings from #317 (luck variant A, padding (ii), soft roles, centered box prior) |
| Comparators | DARKO DPM (daily), DARKO's box DPM, frozen `ei_daily`, `team_daily`, `hca` |
| Periods | 2023–24 and 2024–25 `gold` (previously inspected): 418,479 possessions in 2,423 games; team-game metrics over 2,455 games. 2025–26 `silver` (development-exposed, ADR-0051): 210,318 possessions in 1,221 games; team-game metrics over 1,225 games. Both counts are DARKO's. |
| `lebron-classic` provenance | Uses external constants (boxPIPM, S7 X) fit on seasons that overlap development. #315's classic role rules were revised after a face-validity review that included 2023–26 (spec §7). |
| Primary metric | Regular-season possession MSE against unadjusted actual points (×100), on DARKO's exact possessions. Game-clustered 95% interval of the paired difference. An arm "improves" only if the interval lies entirely below 0. |
| Team-game metrics | Margin RMSE, win log loss, Brier, accuracy and calibration over DARKO's games. Each primary arm's raw margin (Σ team rating, minutes and pace held fixed) goes through two heads: `own`, fit on 2021–23 games and frozen, the same construction as DARKO DPM's head in its harness; and `ei39`, the frozen #39 head, which is the literal "matched #39 calibration" of §7. Both are reported (gaps report). Game- and week-clustered intervals. |
| Ablations | 13 per configuration, each changing one element of the primary arm (gaps report) |

## Primary metric: possession MSE

| Arm | 2023–25 MSE | 2025–26 MSE |
| --- | --- | --- |
| DARKO DPM | 14,256.2 | 14,283.8 |
| `ei_daily` | 14,257.8 | 14,285.9 |
| DARKO box DPM | 14,265.9 | 14,296.1 |
| `2026_A` | 14,290.4 | 14,319.4 |
| `classic_A` | 14,296.2 | 14,322.5 |

**Both LEBRON primaries are worse than every possession-level comparator,** by 23–40 points with every interval above 0 in both periods. For example, `2026_A − DARKO DPM` = +34.2 [+30.5, +37.9] (2023–25) and +35.6 [+30.1, +41.4] (2025–26). Part of this gap is structural: LEBRON's possession prediction is level + Σ O − Σ D with no home-court or context term, while DARKO and EI add one (gaps report). The team-game metrics below are not affected by that, because every arm is calibrated through a margin head.

**`classic_A` vs `2026_A` (descriptive, not ranked):** `classic_A` is higher by 5.8 [3.4, 8.0] in 2023–25 and by 3.1 [−0.1, 6.4] in 2025–26.

## Team-game metrics

Margin RMSE and log loss; the full metrics, calibration bins and every contrast are in the JSON.

| Arm | 2023–25 RMSE | 2023–25 log loss | 2025–26 RMSE | 2025–26 log loss |
| --- | --- | --- | --- | --- |
| `2026_A:own` | **13.974** | **0.6035** | 14.626 | 0.6042 |
| `2026_A:ei39` | 14.066 | 0.6089 | 14.725 | 0.6085 |
| `classic_A:own` | 14.141 | 0.6127 | 14.692 | 0.6009 |
| `classic_A:ei39` | 14.128 | 0.6114 | 14.665 | 0.5990 |
| DARKO DPM | 14.061 | 0.6075 | 14.729 | 0.6073 |
| `ei_daily` | 14.091 | 0.6082 | 14.759 | 0.6114 |
| `team_daily` | 14.091 | 0.6097 | **14.544** | **0.5948** |
| `hca` | 15.735 | 0.6897 | 16.430 | 0.6873 |

Paired differences (primary − comparator), with game-clustered 95% intervals; week-clustered intervals agree in sign unless noted:

| Contrast | 2023–25 RMSE | 2023–25 log loss | 2025–26 RMSE | 2025–26 log loss |
| --- | --- | --- | --- | --- |
| `2026_A:own` − DARKO DPM | −0.087 [−0.171, −0.003] | −0.0040 [−0.0083, +0.0007] | −0.102 [−0.236, +0.031] | −0.0031 [−0.0104, +0.0044] |
| `2026_A:own` − `ei_daily` | −0.117 [−0.196, −0.036] | −0.0048 [−0.0090, −0.0004] | −0.133 [−0.239, −0.026] | −0.0073 [−0.0131, −0.0016] |
| `2026_A:own` − `team_daily` | −0.117 [−0.232, −0.001]¹ | −0.0062 [−0.0129, +0.0001] | +0.082 [−0.076, +0.252] | +0.0094 [−0.0001, +0.0194]² |
| `classic_A:own` − DARKO DPM | +0.080 [−0.032, +0.199] | +0.0052 [−0.0017, +0.0117] | −0.037 [−0.224, +0.144] | −0.0064 [−0.0169, +0.0037] |
| `classic_A:own` − `ei_daily` | +0.050 [−0.064, +0.171] | +0.0045 [−0.0025, +0.0113] | −0.067 [−0.252, +0.116] | −0.0105 [−0.0214, −0.0004] |
| `classic_A:own` − `team_daily` | +0.049 [−0.082, +0.179] | +0.0030 [−0.0043, +0.0102] | +0.148 [−0.029, +0.324] | +0.0062 [−0.0037, +0.0167] |
| Both primaries − `hca` | −1.59 to −1.80, all below 0 | −0.077 to −0.088, all below 0 | same | same |

¹ Week-clustered [−0.247, +0.007]. ² Week-clustered [+0.0001, +0.0183].

**Reading:**

- At the game level, `2026_A` with its own head is level with or slightly better than DARKO DPM and `ei_daily` in 2023–25. Its RMSE gain over both, and its log-loss gain over `ei_daily`, have intervals entirely below 0. In 2025–26 it beats `ei_daily` on both metrics; the other contrasts are inconclusive.
- **Under the matched `ei39` head,** neither primary can be told apart from DARKO DPM or `ei_daily` on either metric in either period, with one exception: in 2025–26, `classic_A:ei39` beats `ei_daily` on log loss (−0.0124 [−0.0239, −0.0016]). Separately, in 2025–26 `2026_A:ei39` is worse than `team_daily` on both metrics (RMSE +0.181 [+0.027, +0.335], log loss +0.0137 [+0.0050, +0.0226]).
- `classic_A` is indistinguishable from DARKO, EI and `team_daily` on every contrast except log loss vs `ei_daily` in 2025–26 (better).
- In 2025–26 `team_daily` is the best arm.
- The possession-level deficit therefore does not carry over to team-game prediction once each arm's margin is calibrated.
- **Calibration.** With the `own` heads the calibration slopes are 1.10–1.26, close to the comparators' 1.16–1.34. With the `ei39` head, `2026_A`'s slope is 1.36–1.42, so its probabilities are too compressed; that is consistent with `2026_A:own` scoring better than `2026_A:ei39`, though that difference was not tested.
- `classic_A:own` − `2026_A:own` (descriptive, not ranked; the JSON's `verdict` field on this contrast is mechanical and is not a ranking): +0.167 [+0.081, +0.262] RMSE and +0.0092 [+0.0038, +0.0149] log loss in 2023–25; inconclusive in 2025–26.

## Ablations (possession MSE, ablation − primary)

Negative is better than the primary. Verdicts use the game-clustered 95% interval.

| Ablation | `2026` 2023–25 | `2026` 2025–26 | `classic` 2023–25 | `classic` 2025–26 |
| --- | --- | --- | --- | --- |
| Luck B (shooter only) | +0.00 [−0.57, +0.53] | −0.09 [−0.80, +0.55] | +0.02 [−0.54, +0.54] | −0.20 [−0.85, +0.43] |
| Luck C (shooter-padded) | +0.60 [−0.02, +1.21] | +0.14 [−0.64, +0.85] | +0.45 [−0.17, +1.03] | −0.04 [−0.82, +0.69] |
| **Luck N (no adjustment)** | −0.05 [−1.17, +1.06] | −0.56 [−2.16, +1.01] | **+2.57 [+0.95, +4.26] worse** | +1.50 [−0.60, +3.72] |
| Padding (i) | **−0.55 [−0.75, −0.32] better** | **−0.40 [−0.70, −0.08] better** | +0.41 [−0.37, +1.18] | **+1.52 [+0.16, +2.86] worse** |
| Padding (iii) | **−0.47 [−0.78, −0.17] better** | −0.41 [−0.85, +0.02] | +0.95 [−0.02, +1.91] | **+2.16 [+0.73, +3.65] worse** |
| Padding (iv) | −0.62 [−1.90, +0.74] | +0.94 [−0.85, +2.90] | **+18.8 [+14.4, +23.8] worse** | **+24.8 [+18.6, +31.2] worse** |
| Hard roles | −0.13 [−0.27, +0.02] | −0.03 [−0.22, +0.18] | −0.34 [−0.87, +0.19] | +0.73 [−0.02, +1.52] |
| Centering off | −0.03 [−0.07, +0.02] | +0.02 [−0.02, +0.05] | −0.32 [−1.03, +0.39] | **+0.89 [+0.28, +1.74] worse** |
| Team adjustment | +0.28 [−0.85, +1.35] | +0.80 [−0.76, +2.41] | **+2.29 [+1.13, +3.41] worse** | **+2.14 [+0.48, +3.89] worse** |
| **Zero prior** | **+1.39 [+0.44, +2.37] worse** | **+3.25 [+1.56, +4.94] worse** | **+7.25 [+4.38, +10.18] worse** | **+14.0 [+9.7, +18.2] worse** |
| Other window | **+5.08 [+3.52, +6.65] worse** (season) | **+6.87 [+4.61, +9.30] worse** (season) | **−6.52 [−8.23, −4.82] better** (decay) | **−5.61 [−8.01, −3.32] better** (decay) |
| **Box prior alone** | **+13.7 [+11.5, +15.7] worse** | **+13.9 [+10.6, +17.0] worse** | **+5.32 [+3.46, +7.22] worse** | **+3.86 [+1.29, +6.51] worse** |

**What luck adjustment and roles change (R2):**

- **Luck adjustment does not improve the primary metric** for `lebron-2026`: A vs N is inconclusive in both periods. For `lebron-classic`, removing it (N) is worse in 2023–25 (+2.6, interval above 0) and inconclusive in 2025–26. The variant (A vs B vs C) makes no detectable difference. As preregistered, the reference keeps A (project plan rule 3).
- **Role padding (ii) does not beat (iii)** for `lebron-2026`: (i) and (iii) are better than (ii) in 2023–25, and (i) also in 2025–26. For `lebron-classic` the order reverses: (i) and (iii) are worse in 2025–26, and padding (iv) is far worse in both periods. The reference keeps (ii) as documented.
- **Hard vs soft roles** makes no detectable difference in either configuration.
- **The full model beats the box prior alone** in both configurations and both periods, consistent with S1's claim that the prior alone does worse.
- **The box prior beats a zero prior** in both configurations and periods.
- **The decay window beats the single-season window** in both directions: `classic` with a decay window is better, and `2026` with a season window is worse.
- **Team adjustment** hurts `classic` in both periods and is inconclusive for `2026`. Centering off is a near no-op for `2026` (±0.03), as expected by construction (gaps report); for `classic` it is worse in 2025–26 (+0.89 [+0.28, +1.74]) and inconclusive in 2023–25, because classic's centering constant varies more across dates and seasons.

## Next-season independent RAPM

Correlation of season s's end-of-season as-of rating with an independent zero-prior single-season RAPM on season s+1 (players with 250+ possessions per side, rated at the end of s; label defined in the gaps report).

| Pair | `2026_A` | `2026` box only | `2026` zero prior | `classic_A` | `classic` box only | `classic` zero prior | Players |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2022→23 | **0.449** | 0.398 | 0.400 | 0.416 | 0.410 | 0.362 | 401 |
| 2023→24 | **0.444** | 0.322 | 0.437 | 0.391 | 0.358 | 0.448 | 417 |
| 2024→25 | **0.469** | 0.336 | 0.450 | 0.418 | 0.381 | 0.433 | 418 |

Possession-weighted RMSE of the total against the label (lower is better):

| Pair | `2026_A` | `2026` box only | `2026` zero prior | `classic_A` | `classic` box only | `classic` zero prior |
| --- | --- | --- | --- | --- | --- | --- |
| 2022→23 | 1.740 | 1.589 | 1.725 | 2.725 | 2.873 | **1.350** |
| 2023→24 | 1.790 | 1.700 | 1.732 | 2.805 | 2.933 | **1.309** |
| 2024→25 | 1.701 | 1.601 | 1.738 | 2.541 | 2.616 | **1.378** |

RMSE and correlation disagree. The label is a zero-prior ridge, so it is strongly shrunk, and RMSE rewards arms whose scale matches it. `classic` zero prior has the lowest RMSE because it is built the same way. `classic_A` and `classic` box only have the highest RMSE because of `classic`'s wide prior spread (see the agreement section). Ranking quality is better read from r.

`2026_A` has the highest r_total in every pair except 2023→24, where `classic` zero prior is slightly higher (0.448 vs 0.444). Offense is predicted better than defense in every arm (r_offense 0.40–0.49, r_defense 0.20–0.41). 53–71 players with labels were unrated at the end of s and are reported in the JSON, not imputed. The development pairs 2020→21 and 2021→22 (in the freeze record) show the same ordering for the primaries.

## Year-to-year stability

Correlation of a player's total rating in consecutive seasons (players with 2,000+ possessions in both).

| Pair | `2026_A` as-of | `2026_N` as-of | `classic_A` as-of | `classic_N` as-of | `classic_A` descriptive | Players |
| --- | --- | --- | --- | --- | --- | --- |
| 2022→23 | 0.860 | 0.850 | 0.843 | 0.828 | 0.841 | 284 |
| 2023→24 | 0.882 | 0.846 | 0.842 | 0.822 | 0.840 | 276 |
| 2024→25 | 0.866 | 0.833 | 0.802 | 0.783 | 0.794 | 279 |

Luck adjustment (A) is more stable than unadjusted (N) in every evaluation pair for both configurations. In the freeze record's development pairs it is too, with one exception (`2026` as-of, 2005→06). As-of and descriptive clocks are within 0.01 of each other. `2026`'s descriptive stability is inflated by overlapping 10-season windows (gaps report).

## Agreement with published LEBRON (diagnostic only)

Run after the freeze. Published values are BBall Index's (#322, ADR-0052); only aggregate statistics are stored. **Agreement is not evidence of accuracy** (project plan rule 5), and none of it was used to choose or relabel anything. Players with 500+ minutes; total = O + D, defense positive-is-good on both sides. Spearman correlations use average ranks for ties (published values are rounded to two decimals). This section reflects the #383 revision of [lebron-agreement-v1.json](lebron-agreement-v1.json); the first version (#375) used arbitrary tie ranks, left 553 snapshot rows unmapped (mostly pre-2013) (3,694 as-published player-seasons), and compared LA-RAPM only with prior-informed ratings.

| Comparison | Seasons | Player-seasons | `classic_A` r (O / D / total) | `2026_A` r (O / D / total) |
| --- | --- | --- | --- | --- |
| Current `/data/` files (Last-Modified 2026-12) | 11 (2014–25, without 2017) | 3,988 | 0.93 / 0.88 / 0.92 | 0.90 / 0.79 / 0.89 |
| As published: one Wayback snapshot per season | 11 (2009–22, without 2011, 2013, 2017) | 3,888 | 0.93 / 0.91 / 0.93 | 0.93 / 0.86 / 0.92 |

- **As-published snapshots.** For each season, the latest snapshot taken between April 15 and October 1 of the following year; otherwise the earliest later snapshot. 2020–21, 2021–22 and 2022–23 have off-season snapshots. 2009–10 to 2019–20 come from a 2020-12-27 database snapshot. It was taken after the next season began, so it does not meet the issue's "dated before the cutoff" rule (a disclosed deviation). Players are matched to NBA ids through a Basketball-Reference crosswalk built from the current files plus every snapshot table that carries both ids (#383), so no snapshot rows are left unmapped. 2023–24 and later have no qualifying snapshot. The only archived 2023–24 values are in a 2024-04-08 snapshot, taken six days before that regular season ended, which the rule excludes. Per-season r_total for `classic_A` is 0.92–0.95.
- **Scale.** `classic_A` is spread about 1.35–1.6 times as wide as published LEBRON (SD of total 2.74–2.86 vs 1.80–2.03; slope of published on ours 0.58–0.69). `2026_A` matches the published scale (slope 0.81–0.93).
- **Restatement.** Published values have been revised since first publication: as-published vs current r = 0.95 (O), 0.93 (D), 0.95 (total), RMS difference 0.67 on totals, over 2,875 player-seasons. Our ratings agree slightly better with the as-published versions than with the current ones.
- **boxLEBRON vs the #316 prior.** From the box-prior page's 2026-06-14 Wayback snapshot (2014–15 to 2020–21, 1,909 player-seasons; a current-version comparison, not as-published): `classic` r = 0.95 / 0.87 / 0.91 (O / D / total), `2026` 0.91 / 0.79 / 0.89. The as-published snapshots for 2020–21 to 2022–23 (the two season pages' off-season snapshots and the 2023-06-02 database page) give the same picture (classic r_total 0.92).
- **LA-RAPM.** Published luck-adjusted RAPM (2020–21 and 2021–22 only, 737 player-seasons) agrees weakly with our final, box-prior-informed ratings: `classic_A` r_total 0.49, `2026_A` 0.61. That comparison is not like for like, because LA-RAPM has no box prior. Against zero-prior ridges built with the frozen zero-prior λ and variant A targets (#383), agreement is higher, and the scale matches:
  - `classic` zero prior (single season): r = 0.74 / 0.67 / 0.72 (O / D / total). By season, r_total is 0.89 in 2020–21 and 0.59 in 2021–22. SD of total is 1.11, against LA-RAPM's 1.16.
  - `2026` zero prior (decay window): r_total 0.65, SD 1.92.
  - So published LA-RAPM behaves like a prior-free single-season RAPM. The 2021–22 snapshot is dated 2022-06-07, before that season's Finals ended, which may explain part of the lower agreement that season.
  - Published LA-RAPM agrees only 0.66 with published LEBRON itself (SD 1.16 vs 1.83), as expected of a prior-free component.

## Conclusions

- **Possession level.** Neither LEBRON configuration matches DARKO or EI on the primary metric. Part of the gap is the missing context term, which is faithful to S8.
- **Game level.** Under the matched #39 head (`ei39`), both configurations are level with DARKO and EI in both periods (except a `classic` log-loss gain over EI in 2025–26), and `lebron-2026` is worse than `team_daily` in 2025–26. With its own frozen head, `lebron-2026` is level with or slightly better than DARKO and EI in 2023–25, and better than EI in 2025–26. `lebron-classic` is level with the comparators under either head. Neither beats `team_daily` in 2025–26.
- **R2 (luck and roles).** Luck adjustment makes players' ratings more stable year to year, but improves possession MSE only for `classic` in 2023–25. Soft vs hard roles changes nothing detectable. Role padding (ii) is not the best padding for `2026`. The box prior, the full model over the prior alone, and the decay window are the elements with clear, consistent effects.
- **Agreement.** `lebron-classic`, the configuration built to follow BBall Index's documented method, ranks players most like published LEBRON (r 0.93 as published), but its scale is too wide. Published LA-RAPM is closer to a zero-prior single-season ridge (r 0.72, same scale; 0.89 in 2020–21, 0.59 in 2021–22) than to the final ratings.
