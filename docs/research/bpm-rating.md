# BPM 2.0 ratings: both clocks, nine arms and the team adjustment (#337)

This implements [spec sections 3 and 4](bpm-methodology.md) and [ADR-0055](../DECISIONS.md#adr-0055--bpm-20-reference-and-use-of-published-bpm-values). The code is `bil.models.bpm.rating` (SQL pipeline, CLI, summary) and `bil.models.bpm.spec` (constants, arms, helpers). The machine-readable summary, with no player-level data, is [bpm-rating-v1.json](bpm-rating-v1.json). Nothing here is scored against any outcome: #338 does that after its freeze.

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| S8's coefficients, constants, position and role regressions, shrinkage, low-minute regression and VORP | **Documented** |
| TSA = FGA + 0.44 FTA, the share-per-possession reading of "% of team", possession weights, `T-sos` | **Inferred** |
| `pts-fit` B, the lead-correction reconstruction, bisection normalization, carry, the as-of application | **Original** |
| `T-raw`, `lead-off`, `T-off`, `T-pad`, `pos3`, `pts-season`, `pts-off`, `carry-none` | **Experimental** |
| Every number below | **Experimental** |

No published BPM, OBPM, DBPM or VORP value was read, looked up or used (project plan rules 1 and 5). Nothing was fit, tuned or selected.

## Build receipt

| Item | Value |
| --- | --- |
| Command | `python -m bil.models.bpm.rating <data_root> <data_root>/processed/bpm-rating-v1` |
| Output | `data/processed/bpm-rating-v1/` (gitignored): per season `<label>.season.parquet` and `<label>.asof.parquet`, plus `manifest.json` |
| Seasons | 2003-04 to 2025-26 (23), both clocks |
| Manifest SHA-256 | `340ba0038c1c1449c4956493c6db4721f0acfc32ce50ed3e37cea37bdc2b23a6` |
| Code commit recorded in the manifest | `d5f02e890b71869f387e8bbec3345c5017338cd5` |
| Runtime | 40.8 s on one machine |
| Peak memory | 1,006,354,432 bytes (0.94 GiB) |
| `pts-fit` B | 1.072722 (league PTS per TSA, 2003-04 to 2015-16 team logs) |
| Largest team-invariant violation | 5.3e-14 (limit 1e-6) |
| Null or non-finite final BPM, OBPM or DBPM | 0 on either clock, every arm |
| Seasons without model rows (L-bar = 0) | 2003-04, 2011-12, 2013-14, 2017-18 |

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

One row per player and cutoff. Descriptive files have one cutoff (`9999-12-31`). As-of files have one cutoff per regular-season game date, using games strictly before it. Shared columns: `season`, `clock`, `cutoff`, `player`, `mp`, `g`, `poss`, `share` (sum of stint possession shares), `position`, `role` (regression values; the `pos3` arm uses 3.0), `pts_shift_fit` and `pts_shift_season` (the adjusted-points shift per 100; `pts_off` has none). Per arm, prefixed by the arm name: `raw_bpm`, `raw_obpm`, `raw_dbpm`, `team_c`, `team_c_o`, `pre_bpm`, `pre_obpm` (the team-adjusted values before the as-of regression, which satisfy the invariants), `bpm`, `obpm`, `dbpm`, and on the descriptive clock `vorp`. Stint-level values are aggregated to player level by possession weight, so the invariants hold at stint level (checked in the build) and not for traded players' aggregates.

As-of rows exist for every player with minutes before the cutoff and every player with a previous-season descriptive rating (a zero-minute row equals his carry target). A player with neither has no row.

## Descriptive sanity summaries

Minute-weighted league mean of raw BPM before the team adjustment, team constants (5th, 50th and 95th percentile over players, each player carrying his team's constant), position and role standard deviations (minute-weighted; both means are 3.0 by construction), total VORP, and the count of players under 100 minutes with |BPM| over 15. The last column counts as-of carry-only rows (zero minutes) whose rating, the carried target, has |BPM| over 15 (summed over cutoffs).

| Season | Players | League mean raw BPM | Team constant p05 / p50 / p95 | Position SD | Role SD | VORP total | Under 100 min, abs(BPM) > 15 | Carry-only rows, abs > 15 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2003-04 | 442 | 8.84 | -9.83 / -8.96 / -7.79 | 1.29 | 0.98 | 290 | 7 | 0 |
| 2004-05 | 464 | 8.68 | -9.90 / -8.67 / -7.63 | 1.30 | 1.03 | 298 | 4 | 895 |
| 2005-06 | 458 | 8.45 | -9.57 / -8.50 / -7.50 | 1.30 | 1.07 | 298 | 3 | 364 |
| 2006-07 | 458 | 8.35 | -9.08 / -8.56 / -7.13 | 1.31 | 1.05 | 298 | 5 | 188 |
| 2007-08 | 451 | 8.85 | -9.88 / -9.01 / -7.29 | 1.29 | 1.01 | 299 | 1 | 650 |
| 2008-09 | 445 | 8.76 | -10.39 / -8.85 / -7.25 | 1.30 | 0.98 | 299 | 5 | 47 |
| 2009-10 | 442 | 8.75 | -9.79 / -8.83 / -7.50 | 1.29 | 1.00 | 299 | 2 | 507 |
| 2010-11 | 452 | 8.84 | -9.96 / -9.00 / -7.61 | 1.30 | 1.02 | 299 | 3 | 328 |
| 2011-12 | 478 | 8.95 | -10.07 / -8.90 / -8.07 | 1.29 | 1.06 | 241 | 3 | 174 |
| 2012-13 | 469 | 9.17 | -10.42 / -9.05 / -8.26 | 1.31 | 1.03 | 298 | 7 | 489 |
| 2013-14 | 482 | 8.94 | -10.25 / -9.05 / -7.89 | 1.28 | 1.00 | 300 | 4 | 1,110 |
| 2014-15 | 492 | 9.13 | -10.83 / -8.99 / -8.46 | 1.27 | 0.95 | 297 | 4 | 648 |
| 2015-16 | 476 | 9.22 | -10.51 / -9.33 / -8.10 | 1.22 | 0.96 | 298 | 2 | 328 |
| 2016-17 | 486 | 9.47 | -10.28 / -9.55 / -8.36 | 1.17 | 1.02 | 298 | 6 | 324 |
| 2017-18 | 540 | 9.51 | -10.51 / -9.55 / -8.40 | 1.14 | 0.95 | 300 | 8 | 1,008 |
| 2018-19 | 530 | 9.77 | -10.81 / -9.83 / -8.78 | 1.11 | 0.97 | 298 | 11 | 920 |
| 2019-20 | 529 | 9.69 | -10.96 / -9.66 / -8.34 | 1.09 | 0.98 | 256 | 6 | 1,562 |
| 2020-21 | 540 | 10.09 | -11.34 / -10.18 / -8.93 | 1.06 | 1.01 | 262 | 8 | 705 |
| 2021-22 | 605 | 10.13 | -11.54 / -10.06 / -8.83 | 1.07 | 0.95 | 299 | 17 | 1,069 |
| 2022-23 | 539 | 9.97 | -11.05 / -9.86 / -9.32 | 1.09 | 0.99 | 298 | 8 | 2,632 |
| 2023-24 | 572 | 10.65 | -12.02 / -10.59 / -9.57 | 1.05 | 0.97 | 299 | 10 | 1,072 |
| 2024-25 | 569 | 10.71 | -12.34 / -10.74 / -9.60 | 1.04 | 0.96 | 298 | 6 | 1,398 |
| 2025-26 | 582 | 10.59 | -12.07 / -10.40 / -9.25 | 1.01 | 0.96 | 299 | 3 | 909 |

- **Drift check (spec section 7).** The league mean of raw BPM before the team adjustment ranges from 8.35 to 10.71 across 2003-04 to 2025-26, a range of 2.37 points per 100. This exceeds the 1-point threshold, so it is **reported, not fixed**: `pts-season` is already in the arm grid, and `bpm2` keeps the documented formula. The mean sits near +8 to +11 because raw BPM is an intercept-free sum that the team constant then shifts.
- **Team constants.** Medians run from -10.74 to -8.50, with the fifth percentile reaching about -12 in 2023-26. S8's "typical about -8" is met only roughly: the constants are consistently more negative than -8, and drift more negative in the 2020s. The mean raw BPM drift above is the other face of the same trend. This is a descriptive observation; no value was adjusted.
- **VORP.** About 300 per season, as (BPM + 2.0) times the possession share times games over 82 sums to roughly 2 per player-slot over 150 slots. The shortened 2011-12 (66 games) and 2019-20 (about 70) seasons are lower.
- **Final mean.** The minute-weighted mean of final BPM is near 0.0 every season, so the team adjustment recenters the league.
- **Position and role.** Position SD about 1.0 to 1.3 and role SD about 1.0 within a mean of 3.0. The position spread narrows from 1.29 to 1.01 across the period.

## Deviations, readings and open issues

Everything below is the closest literal reading where the spec was silent or ambiguous, and is **Original** unless noted.

1. **Carry targets are unregressed descriptive BPM (spec 3.8, literal).** The descriptive clock applies no low-minute regression, so a player with very few minutes in season s-1 carries an extreme target into season s. A zero-minute as-of row equals that target, and a low-minute row is dominated by it (weight w up to 150 minutes against MP). The last column of the table counts the consequence: for example 2,632 carry-only rows in 2022-23 with |BPM| over 15, and at least one carry-only target above 100 in 2018-19. Because of this the as-of `bpm2` output is heavy-tailed for fringe players. It is the specified behaviour, and #338's predictor is a sum over on-court players, so a fringe player's wild rating enters when he is on the court. **Decision for the lead:** keep it as specified and report the effect in #338, or amend the spec (for example carry targets that apply S8's low-minute regression to the descriptive rating). No arm implements the alternative.
2. **L-bar (spec 3.6).** `model_row` has no score columns, so the margin at the start of each possession is reconstructed from cumulative `model_points` within the game: for the possession's offense, own points minus opponent points before it. L-bar is the plain mean of that margin over the team's own offensive possessions (regular season, strictly before the cutoff for as-of). It excludes the opponent's possessions, which a "team's possessions" reading could include.
3. **`T-pad`.** The whole padded target (box, schedule and lead terms) is pulled toward the team's previous-season descriptive `bpm2` target, T and T_O separately, with the team's possessions as the weight on both. A team without a previous season uses 0. The descriptive clock is not padded.
4. **Cutoffs.** One per distinct regular-season game date in the team logs (the same convention as PIPM). The first date has no prior games, so its rows are carry-only.
5. **Listed position.** SportsDataverse `position` per player, taking the first value ordered by team id when a player has several roster rows; the descriptive clock reads `rosters_<year+1>`, the as-of clock `rosters_<year>`.
6. **Player-season aggregation (spec 3.7).** Stint values are combined by possession weight, or by minutes when a stint has no possessions. A zero-possession stint has zero rates and share and is finite.
7. **Normalization weights.** Minutes in the team stint (spec 3.2), solved to |mean - 3| < 1e-9 by bisection over the k range implied by the data.
8. **VORP** uses each stint's team games before the cutoff (descriptive: the team's regular-season games in the logs, which for 2025-26 are the games captured so far) over 82.
9. **`pos3`.** The shared `position` and `role` columns keep the regression values; the arm itself uses 3.0 (midpoint coefficients, zero constants).
10. Unknowns 2, 5, 6, 7, 8 and 10 of the spec's register are not ablated, as specified.

## Tests

`tests/test_bpm_rating.py`, synthetic data only:

- S8's LeBron 2017 arithmetic (coefficients at position 2.3 within 0.0015, constants, raw sum 15.6 within 0.15), and SQL against the Python formula;
- an independent plain-Python implementation of spec 3.1 to 3.6 against the pipeline (`T-raw` with and without the lead term);
- the team invariants (sum of share times BPM equals T, and OBPM equals T_O, to 1e-6) on both clocks, with and without traded players, every arm; OBPM + DBPM = BPM; T - T_O decomposition;
- normalization to a mean of 3.0 with clipping binding, shares summing to 5, traded-player stints and VORP;
- no leakage: appending later games leaves every earlier as-of value unchanged, and a game on the cutoff date is excluded;
- low-minute regression, carry (same arm), zero-minute and rookie rows, zero-possession stints, finiteness;
- each arm switch, and the `T-pad` weighting.
