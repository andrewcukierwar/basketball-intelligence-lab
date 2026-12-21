# Issue #750 Protocol — Roster-Events & Injury-Unpadded Return-EB-v5, 70f Audited xSPM, Physical Availability Interactions & Heteroskedastic Calibration (`v3-xRAPM-v7`)

**Status**: Prespecified before development lock and before any Gold/Silver scoring · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#750](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/750) · **Tier**: `retrospective_exposed` (`prospective_claim = false`)

## Objective

Extend the `#748` (`v3-xRAPM-v6`, `offline_advance` `13.7339` combined stress RMSE) incumbent by keeping `#744`'s responsive 6-season `v3-xRAPM-v4` decay (`day_hl = 700.0`, `season_decay = 0.80`, `XRAPM_MAX_SEASON_AGE = 6`, `50/50 Core6 + v3-xRAPM`) untouched while introducing four strictly-causal, fail-closed SHA-256-verified upgrades:

1. **Roster-Events-Aware & Listed-Absence-Unpadded `Return-EB-v5` minutes (`return_eb_v5_minutes`)**:
   - **Pinned transaction history (`retrospective_capture_bound`, ADR-0040 official-date basis)**: SHA-256-verifies `data/processed/roster-events-v2-2026-11-29/roster_events.parquet` (`50336832465a7957b1b5f422620bbf14a446ec5bd102879a545e9b5a0ce81b29`, `2015–2026`, `9,485` rows; `available_at` is capture-bound `2026-11-29`). Respects the `#217` `block` contract: any `(player_id, eff_date)` group containing `block == "same_day_conflict"` is collapsed to a `"SameDayConflict"` sentinel that triggers neither a departure nor an arrival (until superseded by a later clean transaction); `report_name_unverified` rows are retained because `v7` matches strictly on integer `player_id` rather than report names. Every lookup uses strictly prior Eastern calendar dates (`eff_date < g.day`, deterministic same-day tie-breaking `Waive < Trade < Signing < AwardOnWaivers` for non-conflicting dates).
     - *Clean departures*: players in `cand_base` (not listed on today's team injury report) whose latest transaction strictly before `g.day` is a non-conflicting `Trade`, `Signing`, or `AwardOnWaivers` to a different `destination_team_id != team` strictly after their last game played for `team` are removed (`0.0` minutes).
     - *Clean external arrivals & unpadding*: players whose latest transaction strictly before `g.day` is a non-conflicting `Trade`, `Signing`, or `AwardOnWaivers` with `destination_team_id == team` within `1 <= (g.day - arr_d).days <= 180` and `< 10` team games played since `arr_d`, **AND whose last strictly-prior regular-season game before `arr_d` was for a different team (`last_prior_team != team`)** — excluding same-team extensions and re-signings — are seeded from their strictly-prior pre-arrival cross-team competitive-leverage regular-season average (`dt < arr_d`, `(g.day - dt).days <= 450`, last 10 games, `>= 8.0` min/g; ramp `0.90` for `Trade`, `0.80` for `Signing`/`AwardOnWaivers`) on debut (or if they have already played since arrival and are not listed `"out"`). Across their first 10 team games since arrival, conditional minutes are averaged strictly over post-arrival games (`dt_e >= arr_d`, `m > 0`) blended with `prior_est` via `(n_p * new_cond + 2.0 * prior_est) / (n_p + 2.0)` (gently scaled by `0.5 + 0.5 * act_arr` when unlisted and `post_games >= 2` with `act_arr < 1.0`, or decayed by `0.4 ** post_games` when unlisted with `0` games played since arrival).
   - **Listed-absence denominator fix**: when computing the active-play fraction `act` for healthy non-returner players (`st_cur is None and not is_returner`), strictly-prior team games where the player logged `0.0` minutes AND appeared with any status in that game's T−30 injury report (`prior_reps[k].team_statuses(team)`) are excluded from `elig_all` rather than counted as DNP-CDs. When `elig_all` is empty or `act >= 0.99` with at least one listed-absence-excluded game, `weights[pid] = cond_m`; otherwise `0.75 * cond_m * act + 0.25 * baseline_m`.
   - **Softer competitive-leverage blowout weighting**: `blowout_scale = 30.0` (instead of `#748`'s `16.0`), keeping `cap = 40.0`, `prior_n = 50.0` (`EB_PRIOR_N`), and `reason_shrink_n0 = 20.0`.
   - **Intraday T−30 SDV trajectory & prior-game split**: reads all strictly `<= report.origin` valid submitted (`!= "NOT YET SUBMITTED"`) rows in the pinned `2018–2025` SDV injury reports (`SDV_INJURY_SHA256`), tracking each `(game_id, team_id)`'s earliest valid submitted report timestamp `t_first` (note: `previous_status` is populated only in `2018–19`; in `2019–25` trajectory uses multi-snapshot progression and `t_first` late-add detection).
     - For `"questionable"`, status direction is `"up"` if latest status rank exceeds earliest snapshot rank or `previous_status` rank; `"down"` if latest status rank is below earliest snapshot rank or `previous_status` rank OR the player first appeared strictly after `t_first` (late add); `"steady"` otherwise. Bucket key is `f"{reason}_{traj}"`.
     - For `"probable"` and `"doubtful"`, bucket key is `f"{reason}_{'P' if played_prev else 'M'}"` based on whether the player logged `> 0` minutes in the team's immediately preceding regular-season game (`earlier[-1]`).

2. **70-Feature Audited `player_game` `xSPM` (`compute_v7_xrapm_suite`)**:
   - Identical to `#744`'s `compute_v4_xrapm_suite` (`65` base + matchup features, `day_hl = 700.0`, `season_decay = 0.80`, `XRAPM_MAX_SEASON_AGE = 6`, `lam_o = 4000.0`, `lam_d = 5000.0`, `spm_pen = 50000.0`, 3 targets `y_luck_pp100`, `y_pp100`, `y_blend50`), appending 5 strictly daily causal features (`known_ord < cutoff`, `XRAPM_SLOW_HL = 450.0` days) from SHA-256-pinned `features-v2-1-audited/{season}/player_game.parquet` across all 11 available seasons (`2014..2016, 2018..2025`; `2017–18` has no parquet and carries forward exponentially decayed `2016–17` accumulators):
     1. Expected points per FGA: `(xpts_sum + 30.0 * 1.05) / (xfg_fga + 30.0)` for `xfg_fga > 15.0`
     2. Live-ball turnovers per 100 poss: `100.0 * live_ball_turnovers / (poss + 150.0)` for `poss > 30.0`
     3. Dead-ball turnovers per 100 poss: `100.0 * dead_ball_turnovers / (poss + 150.0)` for `poss > 30.0`
     4. Shooting fouls drawn per 100 poss: `100.0 * shooting_fouls_drawn / (poss + 150.0)` for `poss > 30.0`
     5. Rim-contest fouls drawn per 100 poss: `100.0 * rim_contest_fouls_drawn / (poss + 150.0)` for `poss > 30.0`
   - Each appended feature is active-player standardized (`ok = active & isfinite`, `>= 20` active players, clipped to `[-4.0, 4.0]`, zero otherwise), guaranteeing dev-to-stress parity.

3. **Physical Availability & Roster-Continuity Interactions in Stage 1 (`use_ctx = True`)**:
   - Three zero-leakage columns added to `#748`'s 16-column Stage-1 design matrix (zero outside `season >= 2018` / reported availability games):
     - `hca_inj_centered = home_ind * ((h_w.lost + a_w.lost) - 55.0) / 100.0` (ridge penalty `150.0`)
     - `b2b_lost = (b2b_away * a_w.lost - b2b_home * h_w.lost) / 30.0` (ridge penalty `150.0`)
     - `new_tm_share_diff = away_new_share - home_new_share` (ridge penalty `100.0`), where `new_share = sum(m for p, m in minutes[(gid, tm)] if prior_team_reg_games < 5) / 240.0` using strictly prior same-season regular-season games (`dt < g.day`).
   - Stage 2 remains identical to `#748`: `LC xORTG` residual ridge (`PENALTY_LC_XORTG = 250.0`, trained on `years >= 2013 & years <= season & known < cutoff`, floor `50` games).

4. **Walk-Forward Heteroskedastic Platt Calibration (`HetPlatt(inj_tot)`)**:
   - Strictly walk-forward (`years < season & known < cutoff`, floor `200` games, fallback `win_prob_phi(pred, FALLBACK_SIGMA)`):
     - `inj_tot = (h_w.lost + a_w.lost) / 100.0` when `season >= 2018` and `g.game_id in panel_avail` and `(h_w.reason == "reported" or a_w.reason == "reported")`, else `0.0`.
     - Fits `(a, b, c)` by minimizing penalized negative log-likelihood `sum(logaddexp(0, lg) - y_win * lg) + 5.0 * c^2`, where `lg = a + b * pred * exp(-0.5 * tanh(2.0 * c * inj_tot))` (smooth bounded variance scaling in `(-0.5, +0.5)` eliminating clip-boundary kinks), via deterministic `L-BFGS-B` with analytic gradients (`b ∈ [1e-4, 5.0]`, `c ∈ [-1.0, 1.0]`). Fails closed if optimization fails or `b <= 0`.

## Prespecified Candidates (2)

1. **`v7_roster_70f`**: Upgrades 1 (`Return-EB-v5`) + 2 (`70f xSPM`) + 4 (`HetPlatt(inj_tot)`) with `#748`'s exact 16-column Stage-1 head (`use_ctx = False`).
2. **`v7_roster_70f_ctx`**: Upgrades 1 + 2 + 3 (`HCA_inj_centered`, `B2B * lost_30`, `new_tm_share_diff`) + 4 (`use_ctx = True`).

## Controls

- Exact reproductions of **`#748` (`v6_sdv_eb4_lt`)**, **`#744` (`v4_744`)**, **`#742` (`v3_742`)**, **`#740` (`v3_740`)**, and **`Rotation + Return`** (verified on DEV against `v3-xrapm-v6-dev.json`).
- Frozen stress comparators: **`Original Ten`**, **`Ten + Return`**, **`Ten + Return-EB`** (`matched`), and `#729 Rotation`.

## Development Selection Rule (`2021–22` & `2022–23`, 2,460 games)

A candidate passes DEV screening iff all 12 checks hold:
1. `2021–22` RMSE `< Rotation`
2. `2022–23` RMSE `< Rotation`
3. Pooled RMSE `< v3_740`
4. Pooled RMSE `< v3_742`
5. Pooled RMSE `< v4_744`
6. Pooled RMSE `< v6_748`
7. `2021–22` RMSE `<= v6_748 + 0.025`
8. `2022–23` RMSE `<= v6_748 + 0.025`
9. Pooled 95% weekly-clustered paired CI upper bound `< 0` vs `Rotation` (10,000 draws, seed 535)
10. Pooled 95% weekly-clustered paired CI upper bound `< 0` vs `v3_740` (10,000 draws, seed 535)
11. Pooled win log loss `< v6_748`
12. `|margin_bias| <= 0.50` and `|win_bias| <= 0.015`

Winner among eligible candidates minimizes pooled DEV margin RMSE.

## Locked Stress Decision Rule (`2023–26`, 3,680 games)

Identical to `#740` / `#742` / `#744` / `#746` / `#748` (`evaluate_three_control_decision`): requires clearing all 6 hurdles (both-team support `>= 0.95`, point RMSE gain `>= max(0.05, 1% of control)`, weekly-clustered 95% CI upper bound `< 0` over 10,000 draws with seed 535, win log loss `<= control + 0.001`, `|margin_bias| <= 1.0`, `|win_bias| <= 0.02`) against all three controls (`Original Ten`, `Ten + Return`, `Ten + Return-EB`) on **both Gold (`2023–25`) and Silver (`2025–26`)** to earn `offline_advance`; otherwise `retain`.

## Provenance, Parity, and Post-Seal Diagnostic

- **Provenance**: `tier = retrospective_exposed`, `prospective_claim = false`, `roster_events_basis = retrospective_capture_bound_adr0040` (Gold `2023–25` and Silver `2025–26` were previously exposed in `#723`–`#748`; DEV discovery used strictly `<= 2022` seasons). Control reproduction against `v3-xrapm-v6-dev.json` is verified after locking `dev`.
- **Parity**: fail-closed `1e-9` dev-to-stress margin & probability parity across all 6 evaluated models (`rotation`, `v3_740`, `v3_742`, `v4_744`, `v6_748`, selected candidate) and `1e-12` minute parity on `v6_748` and the selected candidate.
- **Post-seal `#671` closing-spread diagnostic**: runs only after sealing `stress/decision.json`, against pinned `lines.parquet` (`322bfd8c…`), strictly `diagnostic_only = true`.
