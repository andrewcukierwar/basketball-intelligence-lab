# xPM features, prior, decayed RAPM and rolling layers (M11a.3, #353)

**Status:** Built. The v2-freeze inputs are `xpm-rapm-v3`, `xpm-prior-v4` and `xpm-rolling-v4` (#428; see [v2 freeze inputs](#v2-freeze-inputs-428-rapm-v3-and-rolling-v4)). Before them came v2 RAPM, v4 prior and v3 rolling and tested on synthetic data. The #425 fixes and the rebuilt prior and rolling layers are described in [#425 revision](#425-revision-prior-v4-and-rolling-v3). Implements [specification](xpm-methodology.md) §3.3 to §3.5, §3.9 and §4 under [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values). Aggregates, including the full penalty-search table: [xpm-features-v1.json](xpm-features-v1.json). Code: `src/bil/models/xpm/{rapm,features,rolling}.py`. Tests: `tests/test_xpm_rapm.py`, `tests/test_xpm_features.py`.

**Labels:** Documented, Inferred, Experimental, Original, as in the specification. Nothing was fit, selected or tuned against xPM, EPM or LEBRON outputs. No metric was computed on outcomes dated 2023-07-01 or later. Ratings for 2023 onward were built from parents and hyperparameters fixed before that date.

## Superseded builds

- `xpm-rapm-v1` is **superseded** (kept, untouched). Its development scoring let the 2021-22 R4 block also score all of 2022-23 (642.7k rows instead of about 418.7k), which contradicts spec §3.3 and #26's `season_blocks`. The v1 selection (h = 730, lambda = 2,000 / 2,000) was therefore biased. `xpm-rolling-v1` consumed it and is superseded too.
- `xpm-prior-v1` (no `after_opener` flag, bubble cell order and roster-date rules differ) and `xpm-prior-v2` (no draft slot) are superseded by `xpm-prior-v3`.
- `xpm-prior-v3` and `xpm-rolling-v2` are **superseded** by `xpm-prior-v4` and `xpm-rolling-v3` (#425). They are kept untouched because `xpm-stack-v2` and `xpm-validation-v1` read them.
- The draft-slot gap is resolved by #413 (PR #416, merged to main as a35bfc9), wired in here.

## Builds (private, gitignored under `data/processed/`)

All three manifests bind code commit `31ea15e` (RAPM v2: the commit before it, `c228d54`, whose `rapm.py` is byte-identical; the manifest records the file hash).

| Directory | Command | Contents |
| --- | --- | --- |
| `xpm-rapm-v2` | `python -m bil.models.xpm.rapm <data> <out> --arms xpm,w2-0,w2-50,raw,ctx-base` | `selection.json` (full search), per arm `r_<arm>.parquet` (weekly decayed R by cutoff and player), `_fits`, `_cells` (cell intercepts), `manifest.json` |
| `xpm-prior-v3` | `python -m bil.models.xpm.features <data> <out>` | `prior_ahead.parquet` (season-ahead P, both variants, `as_of_day`, `after_opener`), `parents.json` (every dated parent's ridge coefficients including `box-now`, alpha search, falsification with and without draft), `manifest.json` |
| `xpm-rolling-v2` | `python -m bil.models.xpm.rolling <data> <out> --prior xpm-prior-v3 --rapm xpm-rapm-v2` | `box_rolling.parquet` (P and B90, both variants), `m60_<arm>.parquet`, `manifest.json` |

Manifests record input SHA-256s, code SHA-256s, git commit, configuration, selection runtime and RSS, runtime and peak RSS. Cutoff dates are `date.toordinal()` integers.

## Hyperparameters (development-period selection, rows before 2023-07-01 only)

- **Decayed RAPM (`xpm`, w25), v2:** half-life **730 days**, **lambda_O = 2,000, lambda_D = 1,000**. #26's coordinate search on the eight origins, each block scoring its own season's regular-season rows. Pooled possession MSE per 100: h = 730: 14,088.66 (2,000 / 1,000); 365: 14,088.90 (1,000 / 1,000); 180: 14,089.85; 90: 14,091.68. The surface is flat (0.02 percent). h and lambda_O are unchanged from v1; **lambda_D moved from 2,000 to 1,000**. The full table of evaluated (lambda_O, lambda_D) pairs per half-life is in the JSON.
- **Box mappings, v3 (with draft):** alpha = 1 for the offense mappings and 100 for the defense mappings (`prior-ahead` and `box-now`), chosen on DARKO M9.4's development folds. The grids are flat (defense RMSE 1.0534 at 100 against 1.0539 at 1).

## Runtime and memory

| Stage | Runtime | Peak RSS |
| --- | --- | --- |
| RAPM selection (472 development fits over 4 half-lives) | 1,378 s | 5.6 GB |
| RAPM v2, five arms, 468 cutoffs each, including selection | 8,852 s (arms 1,413 to 1,543 s) | 5.8 GB |
| Prior v3 (features, parents, both falsifications) | 2.2 s | 0.7 GB |
| Rolling v2 (box layers and five M60 arms) | 253 s | 4.4 GB |

The 12-hour fallback was **not used**; every arm used the weekly cadence. The solver is `bil.models.rapm.targets.fit_joint` unchanged (about 2 to 3 s a fit).

## What was built and what was not

- **Built:** RAPM arms `xpm`, `w2-0`, `w2-50`, `raw`, `ctx-base` (468 weekly cutoffs each, no non-converged solve; opener only for 2011-12, 2013-14 and 2017-18, which have no canonical rows). Prior for 2006-07 to 2025-26. B90, P and M60 on the schedule below.
- **Schedule:** weekly cutoffs (opener, then every 7th day) before 2023, every day from the opener to the last regular-season date for 2023-24 to 2025-26.
- **Not built (v2):** the `gt-weight` and `foul-wide` RAPM arms. #428 builds them in `xpm-rapm-v3` (see [v2 freeze inputs](#v2-freeze-inputs-428-rapm-v3-and-rolling-v4)). No 2023+ evaluation of any rating.

## Original decisions

1. **Model formula.** The spec §3.3 formula reads `a_{s,m,r}`: one unpenalized intercept per season, calendar month and regular or playoff status, one per cell and not per side (the fit does not separate sides). Spec text amended.
2. **Forecast intercept.** A possession whose cell has no fitted intercept uses the latest fitted regular cell at or before it in the same season, else the previous season's last regular cell. A playoff possession uses its season's latest playoff cell, else its season's last regular cell (`rapm.intercept_for`). Fixed before any outcome was scored.
3. **Playoffs.** Spec §3.1 trains on them, so they are in the fit with their own cells. B90 and M60 use regular-season rows only. Playoff cells count months from April, so the 2019-20 bubble's October 2020 cell sorts last. `season_of` assigns July to November 2020 to 2019-20.
4. **Development scoring.** Each block scores only its own season's regular-season rows (B1 fix).
5. **Cells in the solver.** The chronologically last cell is the reference; the others are dense dummy columns of `fit_joint`'s unpenalized block. Effects are zero-mean in each fit (centering is #354's, §3.7).
6. **M60.** Zero-prior uniform-weight ridge on regular-season rows in [max(d - 60, opener), d) with the selected lambdas, the controls and the cells. An empty window (the opener, 30 per arm) writes no row and reads as 0.
7. **B90 and P.** B90 pads toward the league mean of its window pooled with the previous season's league totals rescaled to 12,000 minutes (about three league game nights; not tuned). P reads the previous season's regular and playoff rows with demographics at d. The mappings train on regular plus playoff season rows. Missing previous-season data raises instead of falling back.
8. **Per-36 padding in minutes** (S7 possession X times 48 over league possessions per 48). `fg3_share`, `usage_per_36`, `ts_pct`, `fta_rate` and `pts_per_36` are rebuilt from padded parts. `mpg` pads 5 games and `gs_share` 10. Starts come from pilot opening lineups, or the top-five-minutes proxy for 2003-04, 2011-12, 2013-14, 2017-18.
9. **Demographics and draft slot.** `bil.models.darko.rookie_prior.build_crosswalk_from_draft_history` on each player's debut row, with the pinned SportsDataverse draft history (#413). A draft record is accepted only when its `known_as_of` is on or before the debut date, so no value is read before it was knowable. Pre-1996 veterans stay "missing" (draft terms 0). Age uses the #217 ledger, height the debut-season roster, and the first season the rosters' `exp` field (spec §3.4). Attributes are read at `max(day, known_as_of)`.
10. **Dated season-ahead rows.** A rookie's P is dated at his debut. `prior_ahead.parquet` has `as_of_day` and `after_opener`; #354's season-ahead consumer must filter `as_of_day <= d` with `features.prior_as_of`.
11. **Rolling universe.** Players known by the cutoff who played last season, played this season, debuted this season, or (from #425) logged box minutes in the 1,825 days before the cutoff. This is R's exposure horizon measured at the daily cutoff. R itself is read at the latest weekly cutoff, so the two can differ by up to six days at the boundary.
12. **Ridge.** As the LEBRON box prior: possession-weighted (mean 1) ridge on standardized inputs, players with at least 250 label possessions per side; a constant input gets coefficient 0.

Static-attribute caveat: birth date comes from a ledger captured in 2026 and the roster `exp` fields from rosters of the same release. Both describe facts that were true on the date they are read (restricted to the debut season's roster or earlier for height and first season), but they were recorded later.

## Falsification: demographic prior against box-only (with draft slot)

`prior-ahead` with demographics (including the draft slot) against the same ridge without them (`prior-box`), at the selected alpha, on nine pre-2023 folds (label seasons 2006, 2007, 2015, 2016, 2018 to 2022; 3,914 rows). Each fold trains on the latest extended origin closing the season before and scores the labels of the origin closing that season. Predictions are re-centered to the weighted mean. Rookies have no previous-season minutes (598 rows), low experience is at most two earlier seasons (1,472 rows). MSE is possession-weighted, in points per 100 squared. The difference is box-only minus demographic (positive favors the demographic prior) with a player-clustered 95 percent bootstrap (2,000 resamples, seed 353).

| Slice | Side | Box-only | Demographic | Box minus demo | 95% interval |
| --- | --- | --- | --- | --- | --- |
| All | Offense | 2.323 | 2.332 | -0.009 | -0.040 to 0.022 |
| All | Defense | 1.105 | 1.089 | 0.016 | -0.005 to 0.038 |
| All | Total | 3.716 | 3.714 | 0.002 | -0.038 to 0.047 |
| Low experience | Offense | 2.304 | 2.315 | -0.011 | -0.072 to 0.048 |
| Low experience | Defense | 1.192 | 1.158 | 0.034 | -0.005 to 0.073 |
| Low experience | Total | 3.849 | 3.879 | -0.030 | -0.112 to 0.049 |
| Rookie | Offense | 2.646 | 2.778 | -0.131 | -0.260 to -0.025 |
| Rookie | Defense | 0.982 | 0.980 | 0.003 | -0.052 to 0.052 |
| Rookie | Total | 4.063 | 4.034 | 0.030 | -0.119 to 0.167 |

**Without the draft slot** (same folds, same alpha): total difference all -0.008 (the demographic prior is slightly worse; interval -0.046 to 0.033), low experience -0.051, rookies -0.011; rookie offense -0.139 (interval -0.265 to -0.035). Adding the draft slot moves the totals by 0.01 to 0.04 in the demographic prior's favor but changes no interval's sign.

**Result: the falsification triggered.** No total interval excludes zero in any slice, and rookie offense is significantly worse with demographics. The demographic and draft terms do not reliably improve rookie or low-experience prediction over a box-only league prior. Recorded as a negative result; `xpm` keeps the documented design (demographics on) per project plan rule 3, and the `prior-box` variant is built alongside (`box_p_*`, `box_b90_*`) for #355.

Caveats: fold 2015 uses a seven-year-old parent (`extended@2008-06-18`, because no origin closes 2009 to 2014); the box-only variant reuses the demographic variant's alpha rather than its own; the 2021 and 2022 folds' alpha was selected on the same label seasons (the surface is flat); slices are small (about 66 rookies a fold); labels are #28's retrospective RAPM, not outcomes.

## #425 revision: prior v4 and rolling v3

Code commit `7e8ca61` (branch `claude/issue-425-xpm-features-fixes`). Both manifests bind it.

| Directory | Command |
| --- | --- |
| `xpm-prior-v4` | `python -m bil.models.xpm.features <data> <out>` |
| `xpm-rolling-v3` | `python -m bil.models.xpm.rolling <data> <out> --prior xpm-prior-v4 --rapm xpm-rapm-v2` |

**Fixes.**

1. **Demographics imputation** (`AttributeTable.demographics`). Before the fix, a missing height also overwrote a known age with the training mean, which affected 137 players with a known birth date and no height. The age terms (`age_z`, `age_z2`, `age_hinge34`) and `height_z` are now imputed independently, and `attr_missing` still flags either one missing.
2. **Daily schedule end** (`rolling.cutoff_schedule`). Evaluation seasons previously ran daily only to the RAPM build's last weekly cutoff (opener + 168). They now run to the season's last regular-season date in the box logs.
3. **Returning veterans** (`rolling_box`). Players who missed season − 1 were dropped from the universe until they played. The universe now also admits players with box minutes in the 1,825 days strictly before the cutoff. Membership never reads a game on or after the cutoff, and a test checks this.

**Effect on the builds** (membership and dates only; no 2023+ outcome was scored):

| Season | Last regular date | v2 last cutoff (games after) | v3 last cutoff (games after) | Returning veterans unrated on first game, v2 → v3 |
| --- | --- | --- | --- | --- |
| 2023-24 | 2024-04-14 | 2024-04-09 (43) | 2024-04-14 (0) | 19 → 0 |
| 2024-25 | 2025-04-13 | 2025-04-08 (45) | 2025-04-13 (0) | 18 → 2 |
| 2025-26 | 2026-04-12 | 2026-04-07 (43) | 2026-04-12 (0) | 15 → 1 |

Each of the three players still unrated last played 1,892, 1,995 and 2,751 days earlier. That is outside the 1,825-day horizon, so they have no live R either, and this is the intended boundary.

**Box-mapping alpha.** The selection, rerun on the same development folds, moved both defense mappings from alpha 100 to 1. Defense RMSE went from 1.0534 to 1.0502 (`prior-ahead`) and from 1.0254 to 1.0229 (`box-now`). As before, the grid is flat. Offense stays at 1.

**Falsification rerun** (same folds, rows and bootstrap as above; prior v4; box minus demographic, positive favors demographics):

| Slice | Side | Box-only | Demographic | Box minus demo | 95% interval |
| --- | --- | --- | --- | --- | --- |
| All | Offense | 2.323 | 2.332 | -0.010 | -0.042 to 0.022 |
| All | Defense | 1.101 | 1.083 | 0.018 | -0.004 to 0.041 |
| All | Total | 3.737 | 3.731 | 0.005 | -0.036 to 0.053 |
| Low experience | Offense | 2.304 | 2.313 | -0.008 | -0.069 to 0.050 |
| Low experience | Defense | 1.202 | 1.158 | 0.043 | 0.004 to 0.082 |
| Low experience | Total | 3.873 | 3.868 | 0.005 | -0.080 to 0.087 |
| Rookie | Offense | 2.646 | 2.778 | -0.131 | -0.254 to -0.029 |
| Rookie | Defense | 0.982 | 0.953 | 0.030 | -0.017 to 0.076 |
| Rookie | Total | 4.063 | 4.002 | 0.060 | -0.094 to 0.199 |

Without the draft slot, the total differences are -0.006 for all players, -0.026 for low experience and 0.027 for rookies. Rookie offense is -0.137 (interval -0.262 to -0.034).

**Result: the falsification still triggers.** No total interval excludes zero. Low-experience defense now favors demographics (interval 0.004 to 0.082), but rookie offense remains significantly worse with them. The imputation fix moves the totals by 0.003 to 0.035 in the demographic prior's favor without changing the conclusion. `xpm` keeps demographics on, as before, and `prior-box` stays built for comparison.

## v2 freeze inputs (#428): rapm-v3 and rolling-v4

| Directory | Command | Notes |
| --- | --- | --- |
| `xpm-rapm-v3` | `python -m bil.models.xpm.rapm <data> <out> --possessions xpm-possessions-v3 --arms xpm,w2-0,w2-50,raw,ctx-base,gt-weight,foul-wide` | Selection is rerun on the #427 targets with the same procedure (eight development origins, rows before 2023-07-01; 1,914 s). It again selects **h = 730, λ_O = 2,000, λ_D = 1,000**, with pooled MSE 14,088.82. Seven arms, 468 weekly cutoffs each, no non-converged fit, 13,571 s in total. Manifest commit `97fa6e2`; `rapm.py` is unchanged. |
| `xpm-rolling-v4` | `python -m bil.models.xpm.rolling <data> <out> --prior xpm-prior-v4 --rapm xpm-rapm-v3 --possessions xpm-possessions-v3 --arms xpm,w2-0,w2-50,raw,ctx-base,gt-weight,foul-wide` | The #425 box layers and universe, plus M60 for seven arms (413,596 rows each). `--possessions` must match the RAPM build's possession manifest, which is checked. 384 s, 4.1 GB. Commit `9b1bcff`. |

`gt-weight` uses `gt_weight` (0.5 on garbage-time rows) as a row weight and drops the `garbage` control. `foul-wide` replaces `foul_state` with `foul_state_wide` (≤120 s, offense lead 1–12). Both use `xpm`'s selected h and λ, and neither is re-selected. The full penalty search is in the build's private `selection.json`, and the committed aggregates of the v2 selection stay in [xpm-features-v1.json](xpm-features-v1.json).

## #454 revision: veteran age imputation (prior v5)

**Rule (Original, #454).** v4 gave a player with an unknown birth date the training mean of first-season players' age terms, whatever their experience. Now a veteran (one or more seasons since debut, capped at 15) gets the rookie mean age plus those seasons. Its three age terms (age_z, age_z², hinge) are computed from that age, and `attr_missing` stays 1. Rookies, and players with no attribute record, keep the column means. Before 2023, minute-weighted age rises about 0.95 years per season of experience (22.1 at debut, 25.0 at three seasons, 30.7 at nine, 36.3 at fifteen), so one year per season is a close, simple rule.

**Scope.**
- Unknown birth dates cover 17,399 of 14.3M box minutes (0.12%), and most of those are rookies (15,014 minutes, 195 players).
- Veterans account for about 2,400 minutes across 29 players. These are players who *play* a season after their debut with an unknown birth date.

**Effect on the private build `xpm-prior-v5` against `xpm-prior-v4`** (same inputs, built at `2e207d2`):
- **Season-ahead rows.** 344 of the 625 rows with missing attributes and experience above zero move. These rows cover far more than the 29 veterans above. `prior_rows` projects every player into season + 1 with experience = seasons since debut, so a rookie with an unknown birth date has an experience-1 season-ahead row the next season, whether or not he plays again. 193 of the 344 rows are such experience-1 rows. At a threshold of 0.01 per 100, 202 rows from 170 distinct players move, and 165 of those players are experience-1 rows (#465). Over those 344 rows, mean |Δ(P_O)| + |Δ(P_D)| is 0.172 per 100 (0.095 over all 625), and the largest single side is 0.80. 2,535 other rows (seasons 2022–25) move by at most 0.002 because their parents' ridges are refit. Box-only rows are unchanged.
- **Alpha.** The selection is unchanged (1 for every mapping), and the RMSEs move by at most 2e-4.
- **Falsification.** The demographic-minus-box total difference moves from 0.00539 to 0.00526 (interval about −0.036 to 0.053). Demographics are still not better.

`xpm-freeze-v2` scored `xpm-prior-v4`, and its results stand. v5 enters only a future freeze version.

## Leakage controls and tests

- R and M60 fit rows strictly before the cutoff and at most 1,825 days old; selection takes a development view and refuses rows from 2023-07-01 on.
- A season's parent comes from the latest extended origin closing the previous season or earlier; 2023-24 to 2025-26 use `extended@2023-06-13`. 2004-05 and 2005-06 have no parent and no output.
- Synthetic tests: a fit on the full frame equals a fit on the frame truncated before the cutoff; dev blocks never score another season; playoff rows enter the R fit and not M60; arms differ in target and controls; B90 windows (opener-clipped and 90-day); appending later box games leaves earlier P and B90 unchanged; month intercepts, forecast rule and bubble ordering; `season_of`; missing-source raising; `prior_as_of`; dated parents and the falsification end to end; padding arithmetic and parity with `bil.features.box`; demographics against `RookieAttributes.design`. One real-data test (skipped without the warehouse) checks that every 2022-23 rookie carries a pick or an undrafted flag.

## Risks

- Early-season B90 and M60 are noisy by design; #354 weights them.
- Sparse months give noisy cell intercepts, with no minimum in the forecast rule.
- The chosen half-life is at the top of a flat grid.
