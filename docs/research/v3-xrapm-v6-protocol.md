# Issue #748 Protocol — Extended 2018–2026 SDV Injury Ledger, T−30 Gap Backfill & Long-Term Absence-Shock Head (`v3-xRAPM-v6`)

**Status**: Prespecified before development lock or Gold/Silver scoring · **Tier**: `retrospective_exposed` · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#748](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/748)

## Provenance and exposure caveat

All historical evaluation seasons (`2021–22` & `2022–23` development; `2023–24` & `2024–25` Gold; `2025–26` Silver) were previously inspected in M11, `#686`, `#729`, `#740`, `#742`, `#744`, and `#746`. This experiment adds one new free external dataset — official NBA injury reports for seasons `2018–19` through `2025–26` from `sportsdataverse/sportsdataverse-data` (`nba_stats_injury_report`, stored locally under `data/raw/sdv-injury-reports-748/injury_report_{2019..2026}.parquet`) paired with the existing local `data/raw/m12-sdv/crosswalk/nba_schedule_crosswalk_{2019..2026}.parquet` and `data/raw/m12-sdv/espn/nba_schedule_{2019..2026}.parquet` tipoff schedules. Every local and external parquet, archive, and `#669`/panel-cache manifest read by the pipeline (including all 8 SDV injury reports, all 8 crosswalk parquets, and all 8 ESPN schedule parquets) is verified by fail-closed SHA-256 pins before reading and recorded in `provenance()`. Because all stress seasons have been exposed across prior `#723` iterations and the external reports are retrospective archives, this experiment carries `tier = "retrospective_exposed"` and `prospective_claim = false`. No market odds or closing lines (`#671`) inform training, calibration, tuning, or selection; the closing-spread diagnostic runs strictly after `decision.json` and `predictions.json` are sealed and hashed.

## Components

### 1. Extended 2018–2026 T−30 Injury Ledger & Gap Backfill (`src/bil/models/sub13_v6.py`)
- **Pre-2021 official NBA injury reports (`2018–19`, `2019–20`, `2020–21`)**: Loaded from SHA-256-pinned `injury_report_{2019,2020,2021}.parquet`, joined via SHA-256-pinned `m12-sdv` crosswalk + ESPN schedule `start_date` UTC tipoff timestamps (`origin = tipoff_utc - 30 min`). Each `report_datetime` (published in `America/New_York` Eastern Time, converted to UTC) is strictly filtered to `report_datetime_utc <= origin`. Placeholder `"NOT YET SUBMITTED"` rows are excluded before selecting each team's latest strictly T−30 submitted snapshot; teams with no submitted snapshot before `origin` receive `reason = "missing_team"`. Regular-season games before the NBA's Dec 17, 2018 injury-report archive start have no report entry (`reason = "missing_game"`).
- **2021–26 `#669` primary ledger + fail-closed T−30 gap backfill**: Retains `#669` (`injury-ledger-669/full-v6`, `lead_minutes = 30`) as the primary source for all `2021–26` team-games where `#669` has a reported block (`team_statuses(team) is not None`). Only when `#669` lacks a reported block for a team (`missing_team`, `tip_changed`, etc.) does `merge_reports_with_sdv_backfill` fill that team from the SHA-256-pinned `SDV` report, enforcing the stricter fail-closed cutoff `report_datetime_utc <= min(r6.origin, espn_tip_utc - 30 min)` and `report.day == g.day`.
- **Control isolation**: All baseline controls (`Rotation + Return`, `#740`, `#742`, `#744`, `Ten + Return`, `Ten + Return-EB`) continue to use untouched `#669` reports and the exact `#744` `index_avail` / `index_warm` split so every prior control reproduces identically (`0.00e+00` on DEV).
- **Warm availability minutes & `Return-EB` priors**: `workloads` and `Return-EB-v3` / `Return-EB-v4` run sequentially from `2018–19` onward (`games_18_plus`), warming the Beta-Binomial status (`prior_n = 50.0`) and 5-bucket injury-reason (`n0 = 20.0`) priors over 2,919 pre-2021 availability-era games and supplying real T−30 availability minutes to `warm_v3_net` and `warm_v3_od_asym` for `2018–2020`.

### 2. Long-Term Absence-Shock Feature (`lt_out_30`, `src/bil/models/sub13_v6.py`)
- `#744`'s `lost_30` only sums `OUT` players who still appear in `pure39` (10-game rolling window), assigning `0` lost minutes to rotation players who have missed `>10` games while still listed `OUT`.
- For each game from `2018–19` onward with a reported team block (`hw.reason == "reported"` or `aw.reason == "reported"`), `compute_long_term_out_diff` sums estimated prior regular-season minutes for each player listed `"out"` on the T−30 report who is **absent from `pure39`**, using strictly prior regular-season games (`gid_s.startswith("002")`, `dt < g.day`, `(g.day - dt).days <= 450`, normalized to `240.0` team minutes, arithmetic mean of up to the 10 most recent prior games), included iff `est >= 12.0` minutes.
- Team totals are scaled `/ 30.0`, differenced as `away - home` (positive = away team has more long-term `OUT` minutes, matching `lost_30`), set to `0.0` prior to `2018–19` or on unreported games, and regularized in Stage 1 with ridge penalty `250.0`.

### 3. Untouched `#744` `v3-xRAPM-v4` Backbone & Unified Consensus Head (`src/bil/models/sub13_v6.py`)
- Reuses `sub13_v4.compute_v4_xrapm_suite` identically (`day_hl = 700.0`, `season_decay = 0.80`, `XRAPM_MAX_SEASON_AGE = 6`, `lam_o = 4000.0`, `lam_d = 5000.0`, 65-feature `xSPM` with `spm_penalty = 50000.0`, 3 targets `y_luck_pp100` / `y_pp100` / `y_blend50`, `#691`-compliant `numpy.linalg.cholesky` + `scipy.linalg.solve_triangular` solver) and `V4_FAMBAL_WEIGHTS` (`50%` `Core6` + `50%` `v3-xRAPM-v4`, `slope_hl_days = 250.0`, `w684 = 0.0`).
- `fit_v6_consensus_head` extends `fit_v4_consensus_head` (15 → 16 columns) by:
  1. Activating the availability-era columns (`nd_avail_era` penalty `500.0`, `lost_30` penalty `196.0`, `largest_30` penalty `196.0`, and `lt_out_30` penalty `250.0`) on every game from `2018–19` onward where at least one team has a reported T−30 injury block (`is_avail = g.season >= 2018 and g.game_id in panel_avail and (hw.reason == "reported" or aw.reason == "reported")`).
  2. Keeping Stage-1 `od_penalty = 300.0`, Stage-2 walk-forward `LC xORTG` (`2013+`, penalty `250.0`, floor `50` games), and prior-seasons Platt probability calibration (`years < season & known < cutoff`, floor `200` games) identical to `#744`.

## Prespecified development candidates (`2021–22` & `2022–23`)

Two prespecified candidates are screened strictly on development (`2021–22` & `2022–23`, 2,460 games) against `Rotation + Return`, `#740` (`v3_740`), `#742` (`v3_742`), and `#744` (`v4_744`):

1. **`v6_sdv_eb3_lt`**: Extended 2018–2026 SDV injury ledger + `#669` T−30 backfill + `Return-EB-v3` minutes (`prior_n = 50.0`, `n0 = 20.0`, `cap = 40.0`, `ramp = 0.80`, `min_avg = 8.0`, `lookback = 450` d) + exact `#744` `v3-xRAPM-v4` (`50/50` `V4_FAMBAL_WEIGHTS`) + `fit_v6_consensus_head` (`2018+` avail-era + `lt_out_30` `thresh = 12.0`, `pen = 250.0`).
2. **`v6_sdv_eb4_lt`**: Identical to `v6_sdv_eb3_lt` except using `Return-EB-v4` competitive-leverage (blowout-deweighted) minutes (`scale = 16.0`, default `|margin| = 10.0`, strictly `dt < g.day`).

### Development selection rule
A candidate is eligible iff on pooled development (`2021–22` & `2022–23`):
- beats `Rotation + Return` on RMSE in both `2021–22` and `2022–23`;
- beats `#744` (`v4_744`), `#742` (`v3_742`), and `#740` (`v3_740`) on pooled RMSE;
- stays within `+0.015` RMSE of `#744` in each individual development season (`2021–22` and `2022–23`);
- has weekly-clustered paired 95% CI upper bound `< 0` vs `Rotation + Return` and vs `#740` (`10,000` draws, seed `535`);
- achieves strictly lower pooled win log loss than `#744`;
- satisfies `|margin_bias| <= 0.50` and `|win_bias| <= 0.015`.

Among eligible candidates, the lowest pooled development RMSE wins and is locked by SHA-256 before running stress once.

## Stress decision rule (`2023–26`, 3,680 games)

Identical three-control gate to `#740`, `#742`, `#744`, and `#746` (`evaluate_three_control_decision`), run once on the dev-locked candidate with fail-closed `1e-9` dev-to-stress parity:
- On **both** Gold (`2023–25`, 2,455 games) and Silver (`2025–26`, 1,225 games), against **all three** controls (`Original Ten`, `Ten + Return`, `Ten + Return-EB`):
  - both-team support `>= 0.95`;
  - point RMSE improvement `>= max(0.05, 0.01 * control_rmse)`;
  - weekly-clustered paired 95% CI upper bound `< 0` (`10,000` draws, seed `535`);
  - win log loss `<= control_win_log_loss + 0.001`;
  - `|margin_bias| <= 1.0` and `|win_bias| <= 0.02`.
- Passing all hurdles yields `offline_advance`; failing any hurdle yields `retain`. Additional diagnostic contrasts are reported against `Rotation + Return`, `#740`, `#742`, `#744`, and (strictly post-seal in an isolated command) `#671` closing spreads (`322bfd8c…`).
