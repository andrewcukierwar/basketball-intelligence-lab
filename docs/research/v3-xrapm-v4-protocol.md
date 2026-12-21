# Issue #744 Protocol — `Return-EB-v3` Minutes, Shooter-Skill Spatial `xPTS` `v3-xRAPM-v4` & Warm O/D Consensus

**Status**: Prespecified before development lock or Gold/Silver scoring · **Tier**: `retrospective_exposed` · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#744](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/744)

## Provenance and exposure caveat

All historical seasons here (`2021–22` & `2022–23` development; `2023–24` & `2024–25` Gold; `2025–26` Silver) were previously inspected in M11, `#686`, `#729`, `#740`, and `#742`. Several auxiliary `xSPM` tables (`nba-draft-2026-12-07`, `pre-nba-674`, `synergy-673`, `matchups-v2-reviewed`) and audited play-by-play shot/possession tables (`features-v2-1-audited`) are retrospective local tables verified by fail-closed SHA-256 pins rather than independently notarized pre-tip live feeds. Accordingly, this experiment carries `tier = "retrospective_exposed"` and `prospective_claim = false`. No market odds or closing lines (`#671`) inform training, calibration, tuning, or selection; the closing-spread comparison runs strictly after `decision.json` and `predictions.json` are sealed and hashed.

## Components

### 1. `Return-EB-v3` strictly-causal minutes (`src/bil/models/sub13_v4.py`)
Extends `#740`/`#742` `Return-EB` using only the already-pinned `#669` injury ledger (`full-v6` at `T−30` minutes before printed tip) and strictly-prior completed box scores (`BoxIndex`):
1. **Long-term returner & newly active player recovery**: For any reported team-game, any player NOT in `pure39` who either (a) was listed `out` on at least one of the team's last 3 strictly-prior `#669` reports and is NOT listed `out` today, or (b) is explicitly listed `probable`, `questionable`, or `doubtful` on today's `T−30` report, is recovered using `0.80 ×` the mean of their up-to-10 most recent strictly-prior positive-minute regular-season games (across all teams, within 450 days before `game.day`) whenever that average is at least `8.0` minutes.
2. **Report-verified DNP-CD vs injury separation**: For `pure39` players not listed on today's report who had a zero-minute game in the team's last 3 games (`history[-3:]`), the returning-injured boost `(0.75 * conditional + 0.25 * baseline)` is applied ONLY if the player appeared on that prior missed game's `#669` report (`team_statuses(team)`). Healthy DNP-CDs (unlisted on the prior game's report) retain their active participation multiplier `0.75 * conditional * active + 0.25 * baseline`.
3. **Realistic starter minute cap**: Water-filling allocation caps individual projected minutes at `eff_cap = max(40.0, 240.0 / n_active + 1e-6)` instead of `48.0`.
4. **Hierarchical `#669` reason-bucket walk-forward Empirical Bayes**: Classifies each `T−30` player listing into one of five reason buckets (`gleague`, `illness`, `mgmt_rest`, `personal`, `injury`) from the last pre-tip report (`minutes_before_printed_tip >= 30`, verified against `#669` `games.parquet` and `players.parquet` SHA-256 pins). Walk-forward play probability for `(status, reason_bucket)` shrinks toward the status-level walk-forward Beta-Binomial rate (`prior_n = 50.0`, `n0 = 20.0`), updating strictly after `known_ord < day_ord`.

### 2. `v3-xRAPM-v4` player suite (`src/bil/models/sub13_v4.py`)
Extends `#742` `v3-xRAPM` with three strictly-causal upgrades, solved in a single `#691`-compliant `numpy.linalg.cholesky` + `scipy.linalg.solve_triangular` weekly factorization across `2016..last_season`:
1. **11 unit-scaled `matchups-v2-reviewed` features** appended to `#742`'s 54 `xSPM` features (65 total features, `450d` half-life): `rating_weighted/rating_pp` (`rating_pp > 5`), `usage_weighted/usage_pp` (`usage_pp > 5`), `creation_weighted/creation_pp` (`creation_pp > 5`), `star_pp/pp`, `guard_pp/pp`, `center_pp/pp` (`pp > 10`), shrunk `(two_fgm + 15.6)/(two_fga + 30.0)` (`two_fga > 1`), shrunk `(three_fgm + 10.8)/(three_fga + 30.0)` (`three_fga > 1`), `100*help_blocks/(help_blocks_pp + 100)`, `100*switches/(switches_pp + 100)`, and `100*tov/(tov_pp + 100)` (each `> 10` pp). Each column is centered and scaled to unit SD strictly over active players with finite values (when at least 20 active players have finite values and `SD > 1e-6`, clipped to `[-4, 4]`), zero otherwise.
2. **Shooter-skill-adjusted spatial `xPTS` target (`y_blend50`)**: For each available season in `features-v2-1-audited` (`2014–2016`, `2018–2025`, all 11 seasons fail-closed SHA-256 verified against `manifest.json`; `2017–18` absent and falls back cleanly to `y_pp100`), joins regular-season shots (`shot.parquet`) onto possessions (`possession_context.parquet`) by `(game_id, stream_revision, team_id = offense_team_id, start_seq <= seq <= end_seq)` ordered deterministically by `(game_date, game_code, possession_seq, seq, player_id)`. Walking chronologically by `game_date`, each shot on day `d` uses strictly-prior exponentially decayed (`500d` half-life) shooter skill over expected `bonus(p) = (prior_pts - prior_xpts) / (prior_fga + 200.0)` to form `y_skill_xpts = y_pp100 + 100 * sum(xpts + bonus - actual_shot_pts)` and `y_blend50 = 0.5 * y_pp100 + 0.5 * y_skill_xpts`.
3. **Four weekly `v3` arms + warm O/D**: Solves `y_luck_pp100`, `y_pp100`, and `y_blend50` simultaneously (`lam_o = 4000`, `lam_d = 5000`, `season_decay = 0.80`, `day_hl = 700d`, `spm_penalty = 50000`, `xSPM` trained strictly on seasons `< eval_season` sliced to `seen_tr` players). Emits `v3_xrapm_luck`, `v3_xrapm_actual`, `v3_xrapm_blend50`, and `v3_xspm_prior` (centered prior `po_l + pd_l`), using the 15th-percentile active-player cold prior for players without matured prior games/possessions. For `2016..2020`, computes warm `v3` net differential (`(off + def)` averaged across the 3 targets using `project_minutes` last-10-game rolling minutes with prior-season fallback); for `2016..last_season` computes warm O/D asymmetry `(home_off - away_off) - (home_def - away_def)` (using `project_minutes` for `2016..2020` and `Return-EB-v3` minutes for `2021+`).

### 3. Unified consensus head (`fit_v4_consensus_head`)
- **Warm Stage-1 replacement (`2016–2020`)**: Uses `warm_v3_net` in place of `#684` for `2016–2020` (`2012–2015` retains `#684` warm history; `2021+` uses the consensus net differential with `slope_hl_days = 250.0` and `w684 = 0.0`).
- **Warm O/D asymmetry column**: Adds `warm_v3_od_asym` (zero for `2012–2015`, populated for `2016+`) with ridge penalty `od_pen = 300.0`.
- **Stage-2 & probability calibration**: Identical walk-forward `LC xORTG` SRS residual (`2013+`, penalty `250.0`, floor `50` games) and out-of-fold prior-seasons Platt calibration (`years < season & known < cutoff`, floor `200` games).

## Prespecified development candidates (2021–22 & 2022–23)

Two prespecified candidates are screened strictly on development (`2021–22` & `2022–23`, 2,460 games) against `Rotation + Return`, `#740` (`v3_740`), and `#742` (`v3_742`):

1. **`v4_fambal_od`**: 50% `Core6` (`1/12` each) + 50% `v3-xRAPM-v4` (`0.15` `v3_xrapm_luck`, `0.15` `v3_xrapm_actual`, `0.10` `v3_xrapm_blend50`, `0.10` `v3_xspm_prior`), `Return-EB-v3`, `Warm v3 (2016–2020)` + `Warm O/D Asymmetry (od_pen = 300.0)`.
2. **`v4_equal10_od`**: Equal-weight `Core6 + 4 v3-xRAPM-v4 arms` (zero hand-tuned arm weights), `Return-EB-v3`, `Warm v3 (2016–2020)` + `Warm O/D Asymmetry (od_pen = 300.0)`.

### Development selection rule
A candidate is eligible iff on pooled development (`2021–22` & `2022–23`):
- beats `Rotation + Return` on RMSE in both `2021–22` and `2022–23`;
- beats `#742` (`v3_742`) and `#740` (`v3_740`) on pooled RMSE;
- stays within `+0.030` RMSE of `#742` in each individual development season (guarding against single-season blowups while acknowledging `2022–23`'s low-variance parity regime);
- achieves weekly-clustered 95% upper CI `< 0` against both `Rotation + Return` and `#740`;
- improves pooled win log loss relative to `#742`;
- satisfies `|margin_bias| <= 0.50` and `|win_bias| <= 0.015`.

Among eligible candidates, the candidate with the lowest pooled development RMSE is frozen in `dev.json` before touching Gold (`2023–25`) or Silver (`2025–26`).

## Stress decision rule (Gold & Silver, score once)

Identical three-control gate as `#740` and `#742` (`evaluate_three_control_decision`): `offline_advance` iff all six hurdles (`support >= 0.95`, point gain `>= max(0.05, 1% of control RMSE)`, weekly-clustered 95% upper CI `< 0`, `win_log_loss <= control + 0.001`, `|margin_bias| <= 1.0`, `|win_bias| <= 0.02`) pass on BOTH Gold and Silver against ALL THREE controls (`Original Ten`, `Ten + Return`, and `Ten + Return-EB` [`matched`]); otherwise `retain`. Reports paired weekly contrasts against `#742`, `#740`, `Rotation + Return`, `Ten + Return`, `Ten + Return-EB`, and `Original Ten`, verifies development-to-stress parity within `1e-9`, and runs the isolated post-decision `#671` closing-spread diagnostic strictly after sealing.
