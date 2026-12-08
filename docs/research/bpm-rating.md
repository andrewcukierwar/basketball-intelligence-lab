# BPM 2.0 ratings: both clocks, nine arms and the team adjustment (#337)

> **Current build: `bpm-rating-v4` (#414, 2026-12-08).** It makes two corrections to v3. Everything else is unchanged.
> 1. **Two-sided L̄.** L̄ now averages each team's start-of-possession margin over its offensive and defensive possessions, so the possession-weighted league mean is exactly 0. In v3, league means were −0.50 to −0.64; in v4, unweighted per-team means are between −0.09 and +0.03.
> 2. **Post-season cutoff.** As-of builds add a cutoff on the day after the last regular-season date. For 2023–24, the final as-of cutoff now sees 593,750 player-minutes, against 586,500 in v3. Previously the 15 final-day games were missing from playoff and end-of-season snapshots.
>
> **Effect on ratings.** Across 6,013 player-seasons with at least 1,000 minutes on the descriptive clock, mean |Δ BPM| is 0.016 and the maximum is 0.022. LeBron's 2016–17 moves from 8.11 to 8.13.
>
> **Build receipt.**
> - Manifest SHA-256 `caf5dcf7efe23f0fd5137a416d7fb41cdf2a353ab235824c60541497f3bbbd63`, commit `da8242d`.
> - 61.5 s, peak RSS 1.30 GB, invariant 5.3e-14.
> - Summary: [bpm-rating-v4.json](bpm-rating-v4.json).
>
> **Scoring status.** The #338 validation scored v3 under `bpm-freeze-v1`, which is now historical and reproducible only at its freeze commit. v4 was rescored under `bpm-freeze-v2` after #403, with no verdict changed ([v2 rescore](bpm-validation.md#v2-rescore-on-bpm-rating-v4-414)). The rest of this page describes v3; items 2 and 4 below note the v4 changes.

This implements [spec sections 3 and 4](bpm-methodology.md) and [ADR-0055](../DECISIONS.md#adr-0055--bpm-20-reference-and-use-of-published-bpm-values). The code is `bil.models.bpm.rating` (SQL pipeline, CLI, summary) and `bil.models.bpm.spec` (constants, arms, helpers). The machine-readable summary, with no player-level data, is [bpm-rating-v3.json](bpm-rating-v3.json). Nothing here is scored against any outcome: #338 does that after its freeze.

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| S8's coefficients, constants, position and role regressions, shrinkage, low-minute regression and VORP | **Documented** |
| TSA = FGA + 0.44 FTA, the share-per-possession reading of "% of team", possession weights, `T-sos` | **Inferred** |
| `pts-fit` B, the L-bar construction from complete scoring, bisection normalization, carry, the as-of application | **Original** |
| `T-raw`, `lead-off`, `T-off`, `T-pad`, `pos3`, `pts-season`, `pts-off`, `carry-none` | **Experimental** |
| Every number below | **Experimental** |

No published BPM, OBPM, DBPM or VORP value was read, looked up or used (project plan rules 1 and 5). Nothing was fit, tuned or selected.

## Build receipt

| Item | Value |
| --- | --- |
| Command | `python -m bil.models.bpm.rating <data_root> <data_root>/processed/bpm-rating-v3` |
| Output | `data/processed/bpm-rating-v3/` (gitignored): per season `<label>.season.parquet` and `<label>.asof.parquet`, plus `manifest.json` |
| Seasons | 2003-04 to 2025-26 (23), both clocks |
| Manifest SHA-256 | `3048d4626d267f17f882a71f17e88efa63afb94a75d207050807bc4ac1730036` |
| Code commit recorded in the manifest | `4d73f2fc8a5e4c77303a7c9182d04e58d11240a7` |
| Runtime | 60.4 s on one machine |
| Peak memory | 1,321,385,984 bytes (1.23 GiB) |
| `pts-fit` B | 1.072722 (league PTS per TSA, 2003-04 to 2015-16 team logs) |
| Largest team-invariant violation | 5.0e-14 (limit 1e-6) |
| Null or non-finite final BPM, OBPM or DBPM | 0 on either clock, every arm |
| Seasons without a pilot build (L-bar = 0) | 2003-04, 2011-12, 2013-14, 2017-18 |
| `score_allocation` points vs team-log `pts` | equal in 100.0% of covered team-games every season (minimum threshold 99%) |

The manifest holds SHA-256 digests of every input (pinned box logs, rosters, model rows and their manifests), the hashes of `rating.py` and `spec.py`, the arm definitions, the cutoff counts and row counts per season and clock, and the invariant check. The DuckDB spill directory sits in a private `.partial` staging directory next to the output. The build writes into a new directory and refuses an existing one.

## Arms

All nine are full pipelines over the same stint table, each with its own carry targets (the same arm's previous-season descriptive rating).

| Arm | Points B | Team target | Lead | Position and role | Carry |
| --- | --- | --- | --- | --- | --- |
| `bpm2` (primary) | `pts-fit` | `T-sos` | yes | regression | yes |
| `t_off` | `pts-fit` | none, final = raw | n/a | regression | yes |
| `t_raw` | `pts-fit` | no schedule term | yes | regression | yes |
| `lead_off` | `pts-fit` | `T-sos` | L-bar = 0 | regression | yes |
| `t_pad` | `pts-fit` | as-of padded toward the prior season (X = 1,007.21) | yes | regression | yes |
| `pos3` | `pts-fit` | `T-sos` | yes | 3.0 for everyone | yes |
| `pts_season` | league PTS/TSA on the clock | `T-sos` | yes | regression | yes |
| `pts_off` | no adjustment | `T-sos` | yes | regression | yes |
| `carry_none` | `pts-fit` | `T-sos` | yes | regression | S8's Est |

## Output columns

One row per player and cutoff. Descriptive files have one cutoff (`9999-12-31`). As-of files have one cutoff per regular-season game date, using games strictly before it. Shared columns: `season`, `clock`, `cutoff`, `player`, `mp`, `g`, `poss`, `share` (sum of stint possession shares), `position`, `role` (regression values; the `pos3` arm uses 3.0), `pts_shift_fit` and `pts_shift_season` (the adjusted-points shift per 100; `pts_off` has none). Per arm, prefixed by the arm name: `raw_bpm`, `raw_obpm`, `raw_dbpm`, `team_c`, `team_c_o`, `pre_bpm`, `pre_obpm` (the team-adjusted values before the as-of regression, which satisfy the invariants), `bpm`, `obpm`, `dbpm`, and on the descriptive clock `vorp`. Stint-level values are aggregated to player level by possession weight, so the invariants hold at stint level (checked in the build) and not for traded players' aggregates. The stint-level audit files `<label>.<clock>.stint.parquet` hold one row per arm, cutoff, team and player: `mp`, `g`, `poss`, `share`, `position`, `role`, `pts_shift`, `raw_bpm`, `raw_obpm`, `raw_dbpm`, `team_c`, `team_c_o`, `pre_bpm`, `pre_obpm`, `lbar`, and the arm's `team_target` and `team_target_o` (null for `t_off`), so that the sum of `share * pre_bpm` over a team's rows equals `team_target` can be checked from Parquet. As-of VORP is not emitted.

As-of rows exist for every player with minutes before the cutoff and every player with a previous-season descriptive rating (a zero-minute row equals his carry target). A player with neither has no row.

## Descriptive sanity summaries

Minute-weighted league mean of raw BPM before the team adjustment, team constants (5th, 50th and 95th percentile over players, each player carrying his team's constant), position and role standard deviations (minute-weighted; the team mean of 3.0 holds per team stint by construction, and player-level means land at about 3.0, within 0.0004, after possession-weighted stint aggregation), total VORP, and the count of players under 100 minutes with |BPM| over 15. The last column counts as-of carry-only rows (zero minutes) whose rating, the carried target, has |BPM| over 15 (summed over cutoffs; all zero in v3).

| Season | Players | League mean raw BPM | Team constant p05 / p50 / p95 | Position SD | Role SD | VORP total | Under 100 min, abs(BPM) > 15 | Carry-only rows, abs > 15 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2003-04 | 442 | 8.84 | -9.83 / -8.96 / -7.79 | 1.29 | 0.98 | 290 | 7 | 0 |
| 2004-05 | 464 | 8.68 | -9.92 / -8.71 / -7.63 | 1.30 | 1.03 | 297 | 4 | 0 |
| 2005-06 | 458 | 8.45 | -9.58 / -8.50 / -7.51 | 1.30 | 1.07 | 298 | 3 | 0 |
| 2006-07 | 458 | 8.35 | -9.09 / -8.57 / -7.11 | 1.31 | 1.05 | 298 | 5 | 0 |
| 2007-08 | 451 | 8.85 | -9.91 / -9.04 / -7.26 | 1.29 | 1.01 | 298 | 1 | 0 |
| 2008-09 | 445 | 8.76 | -10.38 / -8.88 / -7.22 | 1.30 | 0.98 | 299 | 5 | 0 |
| 2009-10 | 442 | 8.75 | -9.82 / -8.80 / -7.48 | 1.29 | 1.00 | 298 | 2 | 0 |
| 2010-11 | 452 | 8.84 | -9.93 / -9.01 / -7.57 | 1.30 | 1.02 | 298 | 3 | 0 |
| 2011-12 | 478 | 8.95 | -10.07 / -8.90 / -8.07 | 1.29 | 1.06 | 241 | 3 | 0 |
| 2012-13 | 469 | 9.17 | -10.48 / -9.06 / -8.24 | 1.31 | 1.03 | 297 | 7 | 0 |
| 2013-14 | 482 | 8.94 | -10.25 / -9.05 / -7.89 | 1.28 | 1.00 | 300 | 4 | 0 |
| 2014-15 | 492 | 9.13 | -10.86 / -9.02 / -8.44 | 1.27 | 0.95 | 297 | 4 | 0 |
| 2015-16 | 476 | 9.22 | -10.53 / -9.33 / -8.06 | 1.22 | 0.96 | 297 | 2 | 0 |
| 2016-17 | 486 | 9.47 | -10.29 / -9.55 / -8.35 | 1.17 | 1.02 | 298 | 6 | 0 |
| 2017-18 | 540 | 9.51 | -10.51 / -9.55 / -8.40 | 1.14 | 0.95 | 300 | 8 | 0 |
| 2018-19 | 530 | 9.77 | -10.80 / -9.85 / -8.76 | 1.11 | 0.97 | 297 | 11 | 0 |
| 2019-20 | 529 | 9.69 | -10.96 / -9.68 / -8.31 | 1.09 | 0.98 | 255 | 6 | 0 |
| 2020-21 | 540 | 10.09 | -11.38 / -10.19 / -8.93 | 1.06 | 1.01 | 261 | 8 | 0 |
| 2021-22 | 605 | 10.13 | -11.57 / -10.08 / -8.84 | 1.07 | 0.95 | 298 | 17 | 0 |
| 2022-23 | 539 | 9.97 | -11.11 / -9.88 / -9.32 | 1.09 | 0.99 | 298 | 8 | 0 |
| 2023-24 | 572 | 10.65 | -12.03 / -10.59 / -9.52 | 1.05 | 0.97 | 298 | 10 | 0 |
| 2024-25 | 569 | 10.71 | -12.36 / -10.72 / -9.62 | 1.04 | 0.96 | 297 | 6 | 0 |
| 2025-26 | 582 | 10.59 | -12.10 / -10.40 / -9.20 | 1.01 | 0.96 | 298 | 3 | 0 |

- **Drift check (spec section 7).** The league mean of raw BPM before the team adjustment ranges from 8.35 to 10.71 across 2003-04 to 2025-26, a range of 2.37 points per 100. This exceeds the 1-point threshold, so it is **reported, not fixed**: `pts-season` is already in the arm grid, and `bpm2` keeps the documented formula. The mean sits near +8 to +11 because raw BPM is an intercept-free sum that the team constant then shifts.
- **Team constants.** Medians run from -10.72 to -8.50, with the fifth percentile reaching about -12 in 2023-26. S8's "typical about -8" is met only roughly: the constants are consistently more negative than -8, and drift more negative in the 2020s. The mean raw BPM drift above is the other face of the same trend. This is a descriptive observation; no value was adjusted.
- **VORP.** About 300 per season, as (BPM + 2.0) times the possession share times games over 82 sums to roughly 2 per player-slot over 150 slots. The shortened 2011-12 (66 games) and 2019-20 (about 70) seasons are lower.
- **Final mean.** The minute-weighted mean of final BPM is near 0.0 every season, so the team adjustment recenters the league.
- **Position and role.** Position SD about 1.0 to 1.3 and role SD about 1.0 within a mean of 3.0. The position spread narrows from 1.29 to 1.01 across the period.

## Deviations, readings and open issues

Everything below is the closest literal reading where the spec was silent or ambiguous, and is **Original** unless noted.

1. **Carry targets apply S8's small-sample rule to the prior season (spec 3.8, amended).** The first build (v1) used the unregressed season s-1 descriptive BPM as the target, which gave cameo players targets above 100 (103 in 2018-19) and thousands of carry-only rows with |BPM| over 15 per season. v1 (`data/processed/bpm-rating-v1`, [bpm-rating-v1.json](bpm-rating-v1.json)) was superseded by v2, and v2 by v3 (see item 2); both are kept only for the record. The carry amendment was made after v1 output had been seen (no outcome was scored). The lead amended the spec on 2026-12-06, before the #338 freeze: the target is (MP' * BPM' + w' * Est') / (MP' + w') with the player's season s-1 MP', G' (all teams), w' = max(0, (450 - MP')/3) and Est' = -4.75 + 0.175 * MP'/(G'+4); OBPM uses Est' * 1.7/2.0. A 2,000-minute player's target equals his prior BPM. In v3 no carry-only row has |BPM| over 15 (maximum 13.74 across all seasons), and 166 rows with current minutes exceed 15 (maximum |BPM| over all rows 20.32). The last table column is therefore 0.
2. **L-bar (spec 3.6), source corrected in v3.** v1 and v2 reconstructed the margin from cumulative `model_row.model_points`. `model_row` is a filtered subset (it omits about 13 possessions and 17 points per team-game), so that margin was wrong (in 2018-19 the reconstructed final margin was off by a mean of 6.7 points). v3 uses the complete scoring in each season's pinned pilot build, verified against its pinned manifest:
   - `possession.parquet`: every regular-season possession (game id prefix `002`) of every status (accepted, excluded and unresolved), restricted to the stream revision the model rows use for that game (the canonical revision). Game dates come from the box logs.
   - `score_allocation.parquet`: the offense's margin at the start of a possession is its points minus its opponent's over all `score_allocation` events of the same game and revision with `seq` below the possession's `start_seq`.
   - L-bar is the plain mean of that margin over the team's own offensive possessions, for games dated before the cutoff on the as-of clock and over the season on the descriptive clock. The opponent's possessions are excluded. Seasons without a pilot build (2003-04, 2011-12, 2013-14, 2017-18) use L-bar = 0.
   - **Score check.** Per team-game, the summed `points_delta` equals the team log `pts` in 100.0% of team-games that have scoring data, in every season (threshold 99%; the build raises below it). Some regular-season games are absent from the canonical scoring data, so coverage of the 2,460 team-games per season is 97.6% to 99.3% (see `score_match` in the manifest and JSON). A team-game with no scoring data contributes no possession to L-bar.
   - L-bar is a small term: its season-level median across teams is between about -0.8 and +0.5 points (an offense is usually slightly behind at the start of its possession, because the opponent has just scored or the score is level), with team values from about -7.6 to +6.5. The per-season percentiles are in the JSON (`lbar_by_season`).
   - **v4 (#414):** L̄ now includes the team's defensive possessions, at the negated margin, which removes the offense-only bias described above.
   - v2 (`bpm-rating-v2`, [bpm-rating-v2.json](bpm-rating-v2.json)) is superseded by v3 for this reason. Team constants, VORP and drift moved only in the second decimal.
3. **`T-pad`.** The whole padded target (box, schedule and lead terms) is pulled toward the team's previous-season descriptive `bpm2` target, T and T_O separately, with the team's possessions as the weight on both. A team without a previous season uses 0. The descriptive clock is not padded.
4. **Cutoffs.** One per distinct regular-season game date in the team logs (the same convention as PIPM). The first date has no prior games, so its rows are carry-only. **v4 (#414)** adds the day after the last date, so the final day's games enter the post-season snapshot. `pipm-rating-v2` still has the v3 convention (relevant for #348).
5. **Listed position.** SportsDataverse `position` per player, taking the first value ordered by team id when a player has several roster rows; the descriptive clock reads `rosters_<year+1>`, the as-of clock `rosters_<year>`.
6. **Player-season aggregation (spec 3.7).** Stint values are combined by possession weight, or by minutes when a stint has no possessions. A zero-possession stint has zero rates and share and is finite.
7. **Normalization weights.** Minutes in the team stint (spec 3.2), solved to |mean - 3| < 1e-9 by bisection over the k range implied by the data.
8. **VORP** uses each stint's team games before the cutoff (descriptive: the team's regular-season games in the logs, which for 2025-26 are the games captured so far) over 82.
9. **`pos3`.** The shared `position` and `role` columns keep the regression values; the arm itself uses 3.0 (midpoint coefficients, zero constants).
10. **Subsets.** `--season` runs fail fast, with an error, when season y-1 is absent for any requested season y above 2003-04, because carry and `T-pad` need it.
11. **As-of VORP** is not computed (the column is absent from as-of files), because spec section 2 makes VORP a descriptive-only estimand.
12. **`t_off` scale mixing.** Under `t_off` the as-of low-minute regression pulls raw BPM (league mean about +9, since there is no team constant) toward Est near -4.75 and toward carry targets that are on the final scale. Low-minute players in the `t_off` as-of arm therefore mix scales, and #338's `T-off` comparison should be read with that in mind: the regularization target is not on the raw scale.
13. Unknowns 2, 5, 6, 7, 8 and 10 of the spec's register are not ablated, as specified.

## Tests

`tests/test_bpm_rating.py`, synthetic data only:

- S8's LeBron 2017 arithmetic (coefficients at position 2.3 within 0.0015, constants, raw sum 15.6 within 0.15), and SQL against the Python formula;
- an independent plain-Python implementation of spec 3.1 to 3.6 against the pipeline (`T-raw` with and without the lead term);
- the team invariants (sum of share times BPM equals T, and OBPM equals T_O, to 1e-6) on both clocks, with and without traded players, every arm; OBPM + DBPM = BPM; T - T_O decomposition;
- normalization to a mean of 3.0 with clipping binding, shares summing to 5, traded-player stints and VORP;
- no leakage: appending later games leaves every earlier as-of value unchanged, and a game on the cutoff date is excluded;
- low-minute regression, carry (same arm), zero-minute and rookie rows, zero-possession stints, finiteness;
- each arm switch, and the `T-pad` weighting.
