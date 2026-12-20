# M12 v3 Recursive-Kalman Dual-Target `v3-xRAPM` + Drift-Proof Consensus Protocol (#742)

**Original · 2026-12-19 · [#742](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/742) (Parent [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723); addresses [#699](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/699)) · written before Gold/Silver scoring**

Read [M12 targets and readiness](sub13-readiness.md), the [#729 historical comparison](sub13-results.md), and the [#740 consensus results](v3-consensus-results.md) first. This is a retrospective research experiment with development-exposed parents (`2021–22` and `2022–23` development; `2023–25` Gold and `2025–26` Silver previously inspected in M11/#686/#729/#740). Nothing here modifies `#44`, `#170`, `#544`, `#680`, or any live job.

## Objective and controls

Predict final home minus away points including overtime at T−30 on every oriented regular-season game in the `#686` extended universe (exact `#536` keys, dates, labels, and counts: `1,230 / 1,225 / 1,225` across `2023–25`). Warm-start on `2012–20`; screen and select strictly on `2021–22` and `2022–23` (`1,230` games each). Score Gold (`2023–24`, `2024–25` pooled) and Silver (`2025–26`) once from a clean, Claude Opus-cleared commit after locking the development decision SHA-256.

Controls on identical stress keys:
1. **Original Ten** (`ten`): frozen `#536` ten-arm ensemble on `pure39` minutes.
2. **Ten + Return** (`ten_return`): frozen `#536` ten-arm ensemble on `#727` `Return` minutes (primary research benchmark per `#723`).
3. **Ten + Return-EB** (`matched`): frozen `#536` ten-arm ensemble on the exact challenger `Return-EB` minutes (matched-minutes control).
4. **Rotation + Return** (`rotation`): frozen `#728`/`#729` challenger baseline.
5. **#740 Core6 + Return-EB + LC xORTG** (`v3_740`): frozen `#740` prior best offline benchmark (`13.797` combined stress RMSE).

## Model specification (frozen constants before scoring)

1. **Walk-forward Empirical Bayes availability (`Return-EB`)**:
   - Exact `#740` procedure on T−30 `#669 full-v6` reports (`prior_n = 50`, centered on `#170` weights, updated strictly from `known_ord < game_day.toordinal()`).

2. **Brand-New M12 v3 Dual-Target Player Impact Model (`v3-xRAPM`)**:
   - **Authenticated inputs (all fail-closed SHA-256 verified)**: `panel-cache-v2` (`2014..last`, regular season only), `player_game_logs.parquet` & `team_game_logs.parquet` (`2014..last`, regular season only), `shotdetail_2013..last.tar.xz` (strictly prior-season spatial `xFG%`), `matchups-v2-reviewed/2017..last.parquet` (regular season only, `game_date + 1 < cutoff`), `player-age-v2`, `nba-draft-2026-12-07` (`draft_season <= season + 1`, matching NBA season-end draft convention where the June 2022 draft precedes `2022–23`), `pre-nba-674` (`ncaa_season_end <= season`, April NCAA end precedes October NBA tip), and `synergy-673` (`season_end <= season`, strictly completed prior NBA seasons).
   - **Strict active-player scoping for zero future-player leakage & exact `1e-9` dev parity**: at every cutoff `(season, cutoff_ord)`, restrict the player basis strictly to causal active players (with ≥1 matured possession `known_ord + 1 <= cutoff_ord` or matured box event before `cutoff_ord`, never including future-season rookies). Mean-centering of `xSPM` priors and the 15th-percentile cold prior are computed strictly over this causal active player set; players with zero prior matured NBA appearances receive the 15th-percentile active-player cold prior, while rookies with ≥1 prior matured appearance receive their prior-centered Cholesky rating incorporating draft and NCAA priors.
   - **Multi-horizon causal `xSPM` prior (`K = 54` features)**:
     - Slow (`HL = 450d`) and fast (`HL = 110d`) exponentially-decayed Bayesian-shrunk box rates (`PTS`, `AST`, `TOV`, `STL`, `BLK`, `OREB`, `DREB`, `PF`, `FGA`, `3PA`, `FTA`, `plus_minus`, `on_off = plus_minus - team_pm * min / 48`, `USG%`, `AST%`, `PIE`, `e_net_rating`), shooting efficiency (`TS%`, `3P%`, `FT%`, `2P%`), spatial shot quality (`xPTS/FGA`, `shot_making_over_exp`, `rim_rate`), `matchups-v2` defensive per-possession difficulty rates (`sum(rating_weighted)/sum(rating_pp)` and `sum(usage_weighted)/sum(usage_pp)`, centered on active matchup-covered players and scaled to unit SD), `panel-cache-v2` opening-possession `starter_rate`, `mpg`, fast-minus-slow role/form deltas, smooth `age` curve, career experience `log1p(poss / 1000)`, rookie-decayed `draft_pick` (`exp(-pick / 14)`), rookie-decayed `pre-nba-674` NCAA rates, and prior-completed-season `synergy-673` PPP & playtype shares.
     - Fit directly on completed prior seasons (`2015..(eval_season - 1)`) sparse possession Gram matrices (`pen = 50,000` on non-intercept `xSPM` weights, `1e-6` on global intercept, `10` on context, `1e6` on mean shift) separately for `y_luck_pp100` (`spm_luck`) and `y_pp100` (`spm_actual`).
   - **Weekly Dual-Target Multi-Season Cholesky RAPM (`v3_xrapm_luck` & `v3_xrapm_actual`)**:
     - At each Monday-week cutoff `cutoff`, accumulate regular-season possession Gram blocks with `max_mature_ord <= cutoff` (game date + 1 <= cutoff) across up to 6 prior seasons (`season_decay = 0.80`, `day_hl = 700d`), weighted by FT-aware `seg_share` and non-garbage-time leverage (`1 / (1 + (|margin|/14)^2)` in Q4, `1 / (1 + (|margin|/22)^2)` in Q1–Q3, `1.0` in OT).
     - Solve `(G_t + diag(pen)) theta = h_t + pen * prior_t` via SPD Cholesky with `lam_o = 4,000`, `lam_d = 5,000` simultaneously for `y_luck_pp100` and `y_pp100`, producing two complementary daily player rating arms (`v3_xrapm_luck` and `v3_xrapm_actual`) in per-100-poss 5-man slot units on `Return-EB` minutes.

3. **Drift-Proof Scale-Matched Consensus (`slope_hl_days = 250.0`)**:
   - Preserve `#684 final-r1` `netdiff_slots` on `2012–20` warm history (`pure39`).
   - From `2021` onward, calibrate each arm's margin slope (`prior_n = 120`, `prior_sd = 6.0`, `prior_slope = 1.0`) and `#684`'s margin slope (`prior_n = 200`, `prior_sd = 7.5`, `prior_slope = 0.80`) using exponentially-decayed matured games (`known_ord < cutoff`, `weight = 2^(-(cutoff - known_ord) / 250.0)`), failing closed if any slope is `<= 1e-6`. Note on retrospective provenance: the `HL = 250d` decay was motivated by a metadata-only snapshot SD check across `2021–25` (zero outcomes inspected) showing `openrapm`'s +33% SD jump in `2023` and `epm_v2`/`ei_daily`'s −12% to −15% SD drop in `2025`, and family weights reflect DEV `Core6` arm-correlation clusters (`0.97–0.99`). Accordingly, this run carries `tier = "retrospective_exposed"` and makes no clean prospective claim.
   - Two predeclared candidate families screened strictly on development (`2021–22` & `2022–23`):
     - **`equal8_xrapm`**: equal weight across the 8 arms (`epm_v2`, `xpm`, `darko_dpm`, `openrapm`, `ei_daily`, `current_pulse`, `v3_xrapm_luck`, `v3_xrapm_actual`), `w684 = 0.0`, standard `#740` 14-column Stage-1 head.
     - **`fambal_xrapm_hca`**: family-balanced consensus (`50%` de-duplicated M11 families: `darko_dpm 0.13`, `epm_v2 0.11`, `current_pulse 0.07`, `ei_daily 0.03`, `xpm 0.09`, `openrapm 0.07`; `50%` dual `v3-xRAPM`: `v3_xrapm_luck 0.25`, `v3_xrapm_actual 0.25`; `w684 = 0.0`) plus an era-decoupled linear HCA trend column (`home_ind * (season - 2012) / 10`, ridge penalty `500.0`) in Stage-1.

4. **Unified Head, Stage-2 `LC xORTG`, and Win Probabilities**:
   - Exact `#740` Stage-1 weekly ridge head (`nd`, `home_ind`, rest/travel/altitude, `pace_dev`, `nd * pace_dev`, `nd_avail_era`, `lost_30`, `largest_30`, plus `hca_trend` for `fambal_xrapm_hca`), exact `#740` Stage-2 `LC xORTG` residual (`pen = 250.0`, `season >= 2013`), and exact earlier-season OOF Platt win-probability calibration (`years < season & known < cutoff`, ≥200 games else `FALLBACK_SIGMA = 13.5`).

## Selection and evaluation rules

- **Development selection (`2021–22` & `2022–23`)**: select the lowest pooled development RMSE candidate among `{equal8_xrapm, fambal_xrapm_hca}` that beats **both** `Rotation + Return` and `#740 Core6` in both development seasons with pooled weekly 95% upper bound below zero vs `Rotation + Return`, pooled log loss degradation ≤0.001, `|pooled margin bias| ≤ 1.0`, and `|pooled win bias| ≤ 0.02`. Save the frozen development lock and its SHA-256 before running stress.
- **Stress evaluation (Gold pooled & Silver)**: require exact development parity (`1e-9`) after extending history to `2025`, exact `#536` ten-arm replay parity, and evaluate all `#723`/`#729` hurdles jointly against `Original Ten`, `Ten + Return`, and `Ten + Return-EB` (`matched`). Report paired weekly contrasts vs `#740 Core6` and `#729 Rotation + Return` alongside absolute RMSE and `MSE − 169`.
- **Isolated closing-spread diagnostic**: run ONLY after `decision.json` and `predictions.json` are written and hashed, verifying `#671` `lines.parquet` SHA-256 on common game IDs. Closing spreads never inform training, calibration, tuning, or selection.
