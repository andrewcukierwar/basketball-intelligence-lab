# Issue #752 Protocol — Joint Hierarchical Team+Player Possession RAPM, Playoff Possessions, Actual-Target xSPM & Early-Season/3-in-4 Physics (`v3-xRAPM-v8`)

**Status**: Prespecified before development lock and before any Gold/Silver scoring · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#752](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/752) · **Tier**: `retrospective_exposed` (`prospective_claim = false`)

## Objective

Extend the `#750` (`v3-xRAPM-v7`, `offline_advance` `13.7312` combined stress RMSE, `+0.0626` vs `#671` closing spreads) incumbent by preserving `#750`'s `Return-EB-v5` projected minutes, `2018–2026` SDV-extended pregame availability ledger, 70-feature audited `player_game` `xSPM`, and 6-season decay schedule (`day_hl = 700.0`, `season_decay = 0.80`, `XRAPM_MAX_SEASON_AGE = 6`) while introducing five strictly-causal upgrades requiring zero new unpinned external files:

1. **Joint Hierarchical Current-Season `(Team O/D + Player O/D)` Possession RAPM (`compute_v8_xrapm_suite`)**:
   - Directly inside the weekly `panel-cache-v2` possession-level ridge solve (`v4._cho_solve_691`, `#691`-compliant), extends the design matrix for current-season (`yr == season`, `max_m <= cutoff`) regular-season possessions with `2 * N_teams` (`60`) current-season team offensive/defensive random-effect columns (`+1` for `offense_team`, `-1` for `defense_team` on each possession; zero on prior seasons `yr < season`):
     - `y_i = ctx_i @ b + (tau_o[off_team_i] - tau_d[def_team_i]) + sum_{p in off5} p_o[p] - sum_{p in def5} p_d[p]`
   - Regularizes current-season team O/D random effects with `V8_TEAM_LAM = 10000.0` (while keeping player O/D ridge `lam_o = 4000.0`, `lam_d = 5000.0` shrunk toward the 70f `xSPM` prior, and context ridge `10.0` with intercept `1e-6`).
   - Centers `tau_o` and `tau_d` across all 30 teams (`to -= mean(to)`, `td -= mean(td)`) and centers active player `o_v` and `d_v` (`o_v -= mean(o_v)`, `d_v -= mean(d_v)`).
   - For each game in the week, a team's total hierarchical net rating on target `t ∈ {luck, actual, blend50}` is `sum((m / 48.0) * p_net[p]) + (tau_o[team] + tau_d[team])`, and its warm O/D components add `tau_o_avg[team]` and `tau_d_avg[team]` to the averaged player O/D sums. Because team O/D effects and player O/D ratings are solved simultaneously on exact 5-man on-court lineups, team random effects capture current-season coaching/scheme/breakout/tanking residuals without player-injury contamination or 5× isotropic player-ridge attenuation.

2. **Prior-Season Playoff Possessions (`~regular`, `w_po = 1.0`, optional per candidate)**:
   - Reads the non-regular (`~z["regular"]`) playoff possessions already stored inside the SHA-256-pinned `panel-cache-v2` `.npz` files (`2014–2025`, ~15k–16.5k possessions/season across 11 seasons; `2017–18` has 0 non-regular rows).
   - Uses exact `z["y_luck_pp100"]`, `z["y_pp100"]`, and `0.5 * (y_luck_pp100 + y_pp100)` with identical score-margin leverage weighting (`1 / (1 + (|m|/14)^2)` in P4, `1 / (1 + (|m|/22)^2)` otherwise, `1.0` in OT).
   - Enters the weekly player+context Gram matrix strictly for completed prior seasons (`yr < season`, `max_m = max(known_ord) + 1 <= cutoff`, `season - yr <= XRAPM_MAX_SEASON_AGE`) weighted by `w_po * (XRAPM_SEASON_DECAY ** age_s) * 2 ** (-max(0, cutoff - max_m) / XRAPM_DAY_HL)`. Playoff possessions never enter `first_seen_mature` or `xSPM` training, preserving exact active-player sets and dev-to-stress parity.

3. **Actual-Target `v3_xspm_actual` Replacing Luck-Only `v3_xspm_prior`**:
   - Replaces the 4th `v3-xRAPM` consensus slot (`v3_xspm_prior = priors[0]`, trained on `y_luck_pp100`) with `v3_xspm_actual = priors[1]` (already computed by the 70f `xSPM` solver trained on actual `y_pp100`), keeping the exact 50/50 family-balanced arm weights (`V8_FAMBAL_WEIGHTS`: `0.50 / 6` per `Core6` arm, `0.50 / 4` per `{v3_xrapm_luck, v3_xrapm_actual, v3_xrapm_blend50, v3_xspm_actual}`).

4. **Universal Stage-1 Physics (`EarlyDecay` + `3-in-4` Schedule Fatigue)**:
   - Strictly causal day-by-day season tracker over `pool` (`compute_season_schedule_features`, updating team counts and prior game dates only after processing all games on `day`):
     - `team_game_num(g) = 0.5 * (home_prior_games + away_prior_games) + 1.0`
     - `early_nd = nd * exp(-(team_game_num - 1.0) / 8.0)` (`V8_EARLY_TAU = 8.0`, ridge penalty `V8_PENALTY_EARLY = 200.0`), capturing early-season prior-rating attenuation (`2012–2022` `N = 13,208`: G01–10 slope `0.825` vs `1.02` midseason).
     - `dens34_diff = away_3in4 - home_3in4` (`V8_PENALTY_3IN4 = 150.0`), where `team_3in4 = 1.0` iff the team played `>= 2` regular-season games in `[day_ord - 3, day_ord - 1]`, else `0.0`.
   - Appends these 2 columns to `#750`'s 19-column Stage-1 design matrix (`21` total columns). Stage 2 (`LC xORTG` residual ridge, `PENALTY_LC_XORTG = 250.0`, `years >= 2013 & years <= season & known < cutoff`, floor `50` games) is unchanged.

5. **Hardened Multi-Factor Heteroskedastic Platt Calibration (`HetPlatt3`)**:
   - Strictly walk-forward (`years < season & known < cutoff`, floor `200` games, fallback `win_prob_phi(pred, FALLBACK_SIGMA)`).
   - Variance covariate vector `z_var = [z_inj, z_late, z_pace]`:
     - `z_inj`: identical to `#750` (`(h_w.lost + a_w.lost) / 100.0` on reported `2018+` availability games, else `0.0`).
     - `z_late = max(0.0, (team_game_num - 65.0) / 17.0)` (`V8_LATE_START_GAME = 65.0`, `V8_LATE_SPAN_GAMES = 17.0`).
     - `z_pace = (float(g.pace_rolling) - PACE_CENTER) / 5.0` (`V8_PACE_SCALE = 5.0`).
   - Fits `(a, b, c_0, c_1, c_2)` minimizing `sum(logaddexp(0, lg) - y_win * lg) + 5.0 * sum(c^2)`, where `lg = a + b * pred * exp(-0.5 * tanh(2.0 * (z_var @ c)))`, via deterministic `L-BFGS-B` with analytic gradients (`b ∈ [1e-4, 5.0]`, `c_k ∈ [-1.0, 1.0]`, relaxed tolerances `gtol = 1e-6`, `ftol = 1e-10`). Accepts convergence when `res.success` or `max(|res.jac|) <= 1e-3`; fails closed otherwise or if `b <= 0` or non-finite.

## Prespecified Candidates (2)

1. **`v8_hier_nop`**: Upgrades 1 (`lam_tm = 10000.0`) + 3 (`v3_xspm_actual`) + 4 (`EarlyDecay` + `3-in-4`) + 5 (`HetPlatt3`), with `w_po = 0.0` (regular-season possessions only).
2. **`v8_hier_po`**: Upgrades 1 (`lam_tm = 10000.0`) + 2 (`w_po = 1.0`, including prior-season playoff possessions) + 3 (`v3_xspm_actual`) + 4 (`EarlyDecay` + `3-in-4`) + 5 (`HetPlatt3`).

## Controls

- Exact reproductions of **`#750` (`v7_750`)**, **`#748` (`v6_748`)**, **`#744` (`v4_744`)**, **`#742` (`v3_742`)**, **`#740` (`v3_740`)**, and **`Rotation + Return`** (verified on DEV against `v3-xrapm-v7-dev.json`).
- Frozen stress comparators: **`Original Ten`**, **`Ten + Return`**, **`Ten + Return-EB`** (`matched`), and `#729 Rotation`.

## Development Selection Rule (`2021–22` & `2022–23`, 2,460 games)

A candidate passes DEV screening iff all 13 checks hold:
1. `2021–22` RMSE `< Rotation`
2. `2022–23` RMSE `< Rotation`
3. Pooled RMSE `< v3_740`
4. Pooled RMSE `< v3_742`
5. Pooled RMSE `< v4_744`
6. Pooled RMSE `< v6_748`
7. Pooled RMSE `< v7_750`
8. `2021–22` RMSE `<= v7_750 + 0.025`
9. `2022–23` RMSE `<= v7_750 + 0.025`
10. Pooled 95% weekly-clustered paired CI upper bound `< 0` vs `Rotation` (10,000 draws, seed 535)
11. Pooled 95% weekly-clustered paired CI upper bound `< 0` vs `v3_740` (10,000 draws, seed 535)
12. Pooled win log loss `< v7_750`
13. `|margin_bias| <= 0.50` and `|win_bias| <= 0.015`

Winner among eligible candidates minimizes pooled DEV margin RMSE.

## Locked Stress Decision Rule (`2023–26`, 3,680 games)

Identical to `#740`–`#750` (`evaluate_three_control_decision`): requires clearing all 6 hurdles (both-team support `>= 0.95`, point RMSE gain `>= max(0.05, 1% of control)`, weekly-clustered 95% CI upper bound `< 0` over 10,000 draws with seed 535, win log loss `<= control + 0.001`, `|margin_bias| <= 1.0`, `|win_bias| <= 0.02`) against all three controls (`Original Ten`, `Ten + Return`, `Ten + Return-EB`) on **both Gold (`2023–25`) and Silver (`2025–26`)** to earn `offline_advance`; otherwise `retain`.

## Provenance, Parity, and Post-Seal Diagnostic

- **Provenance**: `tier = retrospective_exposed`, `prospective_claim = false`, `roster_events_basis = retrospective_capture_bound_adr0040` (identical SHA-256 input pins to `#750`, adding `sub13_v8.py` and `sub13_v8_eval.py` to `SOURCES`).
- **Parity**: fail-closed `1e-9` dev-to-stress margin & probability parity across all 7 evaluated models (`rotation`, `v3_740`, `v3_742`, `v4_744`, `v6_748`, `v7_750`, selected candidate) and `1e-12` minute parity on `return_eb_v4_748` and `return_eb_v5`.
- **Post-seal `#671` closing-spread diagnostic**: runs only after sealing `stress/decision.json`, against pinned `lines.parquet` (`322bfd8c…`), strictly `diagnostic_only = true`.
