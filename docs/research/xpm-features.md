# xPM features, prior, decayed RAPM and rolling layers (M11a.3, #353)

**Status:** Built and verified on synthetic tests. Implements [specification](xpm-methodology.md) §3.3 to §3.5, §3.9 and §4 under [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values). Aggregates: [xpm-features-v1.json](xpm-features-v1.json). Code: `src/bil/models/xpm/{rapm,features,rolling}.py`. Tests: `tests/test_xpm_rapm.py`, `tests/test_xpm_features.py`.

**Labels:** Documented, Inferred, Experimental, Original, as in the specification. Nothing was fit, selected or tuned against xPM, EPM or LEBRON outputs. No metric was computed on outcomes dated 2023-07-01 or later. Ratings for 2023 onward were built from parents and hyperparameters fixed before that date.

## Builds (private, gitignored under `data/processed/`)

| Directory | Command | Contents |
| --- | --- | --- |
| `xpm-rapm-v1` | `python -m bil.models.xpm.rapm <data> <out> --arms xpm,w2-0,w2-50,raw,ctx-base` | `selection.json`; per arm `r_<arm>.parquet` (weekly decayed R by cutoff and player), `r_<arm>_fits.parquet`, `r_<arm>_cells.parquet` (cell intercepts); `manifest.json` |
| `xpm-prior-v1` | `python -m bil.models.xpm.features <data> <out>` | `prior_ahead.parquet` (season-ahead P for both variants), `parents.json` (every dated parent's ridge coefficients, including `box-now`, alpha search, the falsification), `manifest.json` |
| `xpm-rolling-v1` | `python -m bil.models.xpm.rolling <data> <out> --prior xpm-prior-v1 --rapm xpm-rapm-v1` | `box_rolling.parquet` (P and B90, both variants), `m60_<arm>.parquet` per arm, `manifest.json` |

Every manifest records input SHA-256s, code SHA-256s, git commit, configuration, runtime and peak RSS. Cutoff dates are stored as `date.toordinal()` integers.

## Hyperparameters (development-period selection, rows before 2023-07-01 only)

- **Decayed RAPM (`xpm`, w25):** half-life **730 days**, **lambda_O = lambda_D = 2,000**. Selected once by #26's coordinate search on the eight origins (four regular-season blocks of 2021-22 and 2022-23). Pooled possession MSE against unadjusted points per 100: h = 730: 14,073.33; 365: 14,073.44; 180: 14,074.40; 90: 14,076.58. The surface is flat (a 0.01 percent spread). Every other arm reuses the values.
- **Box mappings:** ridge alpha = 1 for all four fits (prior-ahead and box-now, offense and defense), chosen on DARKO M9.4's development folds (contiguous origins closing 2020 and 2021 scoring 2021-22 and 2022-23). The grid is flat near 0.1 to 10.

## Runtime and memory

| Stage | Runtime | Peak RSS |
| --- | --- | --- |
| RAPM selection (472 development fits, 4 half-lives) | about 1,370 s of fits (316 to 379 s per half-life) | |
| RAPM, five arms, 468 cutoffs each | 8,037 s total (1,270 to 1,380 s per arm, no arm near the 12-hour fallback) | 5.9 GB |
| Prior (features, dated parents, falsification) | about 2 s | 0.7 GB |
| Rolling (box layers and five M60 arms) | 231 s | 4.0 GB |

The 12-hour compute fallback (thinning ablation cutoffs to 14 days) was **not used**. Every arm used the weekly cadence. The solver is `bil.models.rapm.targets.fit_joint` unchanged, about 2 to 3 s per fit with the month dummies; no warm start was used.

## What was built

- **RAPM arms:** `xpm` (w25 with full controls), `w2-0`, `w2-50`, `raw`, `ctx-base`. Weekly cutoffs (opening day, then every 7th day to the last regular-season date) for the 18 seasons with canonical rows from 2005-06 on, plus the opening day alone for 2011-12, 2013-14 and 2017-18 (no canonical rows). 468 cutoffs per arm, no non-converged solve. The opening-day fit is the season-ahead R of that season.
- **Box prior:** 20 rates with S7 padding, demographics from `RookieAttributes`, `prior-ahead` and `box-now` ridges per side, dated parents, and the demographic and `prior-box` (box-only) variants. Season-ahead P for 20 output seasons (2006-07 on) at the opener.
- **Rolling layers:** P and B90 on the schedule below, both variants, and M60 for each of the five arms.
- **Schedule:** the RAPM build's weekly cutoffs for seasons before 2023, and every day from the opener to the last regular-season date for 2023-24, 2024-25 and 2025-26.

## What was not built

- **`gt-weight` and `foul-wide` RAPM arms.** The code supports them (`rapm.ARMS`), but the spec needs them only for evaluation seasons and #355. They are not built.
- **Draft slot.** `RookieAttributes` takes the pick from the season-level NBA bios file (`all_seasons.csv`, SHA-256 `993129ee...`, outside the repository). It is not on this machine, so the draft columns (`log1p(pick)/4`, undrafted) are constant 0 and the ridge gives them no weight. The demographic prior here is age, age squared, the 34 hinge, height, experience and a missing flag. The build never reads the bios. If the file is supplied through #307's `build_crosswalk`, `AttributeTable.from_rookie` activates the draft terms with no other change. The #355 `prior-box` arm and this falsification are therefore a test of age, height and experience, not of draft slot. This is a limitation to report, not a fix.
- No standalone 2023+ evaluation of any rating.

## Original decisions (all labeled Original)

1. **Model formula with intercepts.** The spec §3.3 formula now reads `a_{s,m,r}`: one unpenalized intercept per season, calendar month and regular or playoff status. The fit does not separate sides, so there is one intercept per cell. The updated spec text is in [xpm-methodology.md](xpm-methodology.md).
2. **Forecast intercept at an unfitted month.** Scoring a possession whose cell has no fitted intercept uses the latest fitted regular cell at or before it in the same season, else the previous season's last fitted regular cell. A playoff possession uses the latest fitted playoff cell of its season, else its season's last regular cell. The rule was chosen before any outcome was scored (`rapm.intercept_for`).
3. **Playoffs.** The spec §3.1 says regular-season and playoff rows train the RAPM, so they are kept, with their own month cells. The 2021-22 and 2022-23 development blocks score regular-season possessions only. B90 and M60 use regular-season rows only, as §3.5 says.
4. **Cell encoding in the solver.** The chronologically last cell is the reference. The other cells enter as dense dummy columns of `fit_joint`'s unpenalized block. Effects are zero-mean over players in each fit, as `fit_joint` returns them. Effects are in points per 100 possessions, uncentered across the league (#354 centers, §3.7).
5. **Cutoff schedule.** R cutoffs are weekly; playoff days use the last weekly R of the season. No warm start between weeks.
6. **M60.** Zero-prior uniform-weight ridge on regular-season rows in [max(d - 60, opener), d), with the selected lambdas and the same controls and month intercepts. If the window holds no rows (the opener), M60 is absent from the output (read as 0). A window with a collinear control also yields no row.
7. **B90 and P.** B90 pads toward the league mean of the same 90-day window pooled with the previous season's league totals rescaled to 12,000 minutes (about three league game nights; not tuned), so the first days of a season are not driven by one night's data. P uses the previous season's full box rows (regular season plus playoffs), with demographics at d. Both mappings' training inputs also pool regular season and playoffs.
8. **Per-36 padding in minutes.** S7's possession X is converted to minutes as X x 48 / league possessions per 48. The league mean of each rate is the ratio of sums over the same window. `fg3_share`, `usage_per_36`, `ts_pct`, `fta_rate` and `pts_per_36` are rebuilt from padded fg2a, fg3a, fta, tov and the padded percentages. `mpg` pads 5 games and `gs_share` 10 games, toward the league means (Original, as the spec). Starts come from the pilot's opening lineups, and the top-five-minutes proxy for 2003-04, 2011-12, 2013-14 and 2017-18.
9. **Demographics.** Age is read at `max(day, known_as_of)`, so a record dated after the day is never read. `known_as_of` is each player's first box-log date. The season-level date for training rows and the season-ahead file is the opener. Birth dates come from the #217 ledger and height from the dated rosters; both are static facts, with a missing flag and training-mean imputation. Experience is `log1p(min(15, seasons since the first season))`, where the first season is the earliest of the first box-log season (2003-04 on) and the roster-implied season (`exp` on the dated rosters, which covers players who began before the box logs). This replaces the bios field `earlier_bio_season` and the "draft year + 1" fallback that the bios would supply.
10. **Rolling universe.** At cutoff d, the rows are players whose `known_as_of` is on or before d and who either played in the previous season, played this season before d, or debuted this season. A player absent for more than a season and returning gets no row.
11. **Ridge details.** As the LEBRON box prior: possession-weighted (mean-1) ridge on standardized inputs with an unpenalized intercept, players with at least 250 label possessions per side. A constant input (the draft terms, and the no-minutes flag in box-now) gets coefficient 0.

## Falsification: demographic prior against a box-only prior

The test: `prior-ahead` with demographics against the same ridge without them (`prior-box`), at the selected alpha, on the nine pre-2023 folds that have a dated parent and validation labels (label seasons 2006, 2007, 2015, 2016, 2018, 2019, 2020, 2021, 2022). Each fold trains on the latest extended origin closing the season before and scores the labels of the origin closing that season. Predictions are re-centered to the label-possession-weighted mean. Rookies are players with no previous-season minutes (598 rows). Low experience is at most two earlier seasons (1,471 rows). All is 3,914 rows. Entries are possession-weighted MSE (points per 100 squared) and the paired difference box minus demographic (positive favors the demographic prior) with a player-clustered 95 percent bootstrap interval (2,000 resamples, seed 353).

| Slice | Side | Zero | Box-only | Demographic | Box minus demo | 95% interval |
| --- | --- | --- | --- | --- | --- | --- |
| All | Offense | 3.598 | 2.323 | 2.339 | -0.016 | -0.047 to 0.014 |
| All | Defense | 1.302 | 1.101 | 1.079 | 0.022 | -0.001 to 0.047 |
| All | Total | 5.516 | 3.737 | 3.731 | 0.006 | -0.037 to 0.052 |
| Low experience | Offense | 3.024 | 2.304 | 2.312 | -0.008 | -0.069 to 0.052 |
| Low experience | Defense | 1.329 | 1.201 | 1.147 | 0.054 | 0.013 to 0.096 |
| Low experience | Total | 5.049 | 3.876 | 3.862 | 0.013 | -0.074 to 0.098 |
| Rookie | Offense | 3.446 | 2.646 | 2.816 | -0.170 | -0.306 to -0.057 |
| Rookie | Defense | 1.093 | 0.982 | 0.918 | 0.065 | 0.015 to 0.122 |
| Rookie | Total | 5.578 | 4.063 | 4.027 | 0.036 | -0.121 to 0.181 |

**Result: the falsification triggered on the decision metric.** The demographic prior's total MSE is lower in every slice (by 0.2 percent for all players, 0.3 percent for low experience, 0.9 percent for rookies), but no total interval excludes zero. Defense gains are real for low-experience players and rookies (intervals above zero). Offense is worse for rookies (interval below zero). The demographic terms therefore do not reliably improve rookie or low-experience prediction over a box-only league prior in this build, which has no draft slot. This is a negative result recorded as required. The `prior-box` variant is built in parallel (`box_p_*`, `box_b90_*` columns), so #355's ablation toggle is available without a refit. `xpm` keeps the documented design (demographics on), per project plan rule 3.

Caveats: the 2021 and 2022 folds' alpha was selected on the same label seasons (the alpha surface is flat, so the effect is small). The slice sizes are small (about 60 rookies a fold). The labels are #28's retrospective RAPM, not outcomes.

## Leakage controls and tests

- R and M60 fit rows strictly before the cutoff and no more than 1,825 days old. The fit and selection code takes a development view and refuses rows from 2023-07-01 on (`select_hyperparameters`).
- A season's parent comes from the latest extended origin closing the previous season or earlier. 2023-24 to 2025-26 use `extended@2023-06-13` (labels before 2023-07-01). 2004-05 and 2005-06 have no parent and no output.
- Tests (synthetic): a fit on the full frame equals a fit on the frame truncated before the cutoff (R); the B90 window excludes games on or after d and the previous season; appending later box games leaves earlier P and B90 unchanged; month-intercept recovery; the forecast rule; M60's window start; rookie and zero-minute rows are finite; padding arithmetic; unpadded rates match `bil.features.box` aggregates for six box-v1 rates and the five new `Feature` definitions; dated-parent selection; demographics match `RookieAttributes.design` and gate on `known_as_of`.

## Gaps and risks

- Several windows are thin: early-season B90 and M60 are noisy by design and the stack (#354) weights them.
- Months with few possessions give noisy cell intercepts. The forecast rule uses them as fitted, with no minimum.
- The selected half-life (730 days) sits at the top of the grid. The surface is flat across the four values, so the choice is weakly identified.
