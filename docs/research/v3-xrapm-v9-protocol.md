# M12 v3 Iteration 8 (`#754`, `v3-xRAPM-v9`) — Prespecified Evaluation Protocol

- **Issue:** `#754` (parent `#723`; builds directly on merged `#752` / PR `#753` `v3-xRAPM-v8`)
- **Tier:** `retrospective_exposed` (`prospective_claim: false`; Gold `2023–25` and Silver `2025–26` remain exposed stress sets; `#671` closing-line comparison is isolated and `diagnostic_only: true`).
- **Frozen controls reproduced identically:** `v8_752` (`v8_hier_po`), `v7_750`, `v6_748`, `v4_744`, `v3_742`, `v3_740`, `rotation` (`#729`), plus `#536` `ten`, `ten_return`, and `matched` (Ten + Return-EB).

## Prespecified Architecture (`v3-xRAPM-v9`)

All inherited `#752` `v3-xRAPM-v8` inputs, pins, Gram blocks, playoff possessions (`w_po = 1.0`), hierarchical team random-effect ridge (`team_lam = 10,000.0`), player ridges (`lam_o = 4,000.0`, `lam_d = 5,000.0`), decay constants (`season_decay = 0.80`, `day_hl = 700.0`, `max_season_age = 6`), `#691` numpy Cholesky solver (`_cho_solve_691`), and family-balanced 10-arm consensus (`0.5/6` each `Core6` arm, `0.5/4` each `v9` arm, `w684 = 0.0`, `slope_hl_days = 250.0`) are preserved identically, with four strictly-causal additions:

### 1. 82-Feature Anthropometric + Piecewise Aging + BPM-2.0 Nonlinear `xSPM` Prior
- Extends `#752`'s 70-feature joint possession-level `xSPM` prior (`fit_joint_xspm`, `pen = 50,000.0`, context penalty `10.0`, intercept `1e-6`, `1e6` on feature column 0) with **12 physical features**:
  - **Static player anthropometrics (`player_bio_{2013..2026}.parquet`, 14 SHA-256-pinned local files):** For any evaluation or training season `s`, height (`player_height_inches`, valid range `[65.0, 92.0]`, default `78.5`, scaled as `(h - 78.5) / 3.5`) and weight (`player_weight`, valid range `[140.0, 340.0]`, default `215.0`, scaled as `(w - 215.0) / 25.0`) are loaded strictly from files with `end_yr <= s + 1`. *Provenance note (Inferred):* `player_bio_{s+1}.parquet` is a retrospective season snapshot of physical height/weight measurements (including playoff rows for that season, analogous to `player_age`); restricting to `end_yr <= s + 1` ensures zero post-season file drift between DEV (`<= 2022`) and Stress (`<= 2025`).
  - **Piecewise aging splines (2):** Using `birth_ord` and snapshot `cutoff` (`age = (cutoff - birth_ord) / 365.25`, default `9500 / 365.25` when unknown): `age_young = max(0.0, 23.5 - age) / 3.0` and `age_old = max(0.0, age - 29.5) / 4.0`.
  - **BPM-inspired box-score interactions (4, Original):** Products of centered/scaled deviations from the existing slow-block (`450d`, `XRAPM_SLOW_HL`) causal columns (`ast_s = col 2`, `tov_s = col 3`, `fga_s = col 9`, `fta_s = col 11`, `usg_s = col 13`, `ts_s = col 15`):
    1. `(fga_s + 0.22 * fta_s) * ts_s`
    2. `usg_s * ts_s`
    3. `usg_s * ast_s`
    4. `ast_s * tov_s`
  - **Positional height × box-score interactions (4, Original):** Using slow-block (`450d`, `XRAPM_SLOW_HL`) columns `ast_s` (`col 2`), `blk_s` (`col 5`), `orb_s` (`col 6`), `drb_s` (`col 7`), `fg3a_s` (`col 10`):
    1. `h_std * ast_s`
    2. `h_std * blk_s`
    3. `h_std * fg3a_s`
    4. `h_std * (orb_s + drb_s)`

### 2. Causal Daily 3-Point Rate Style Matchup (`m_3p`)
- Built strictly from already-pinned `TEAM_LOG_PATHS` / `TEAM_LOG_SHA256` (`2012–2025`, regular-season `002*` games with `fga > 0`, `fg3_rate = 100 * fg3a / fga`).
- Daily opponent-adjusted O/D ridge SRS (`y_off = mu + hca_sign * hca + off[off_tm] - def[def_tm]`, `hca_sign = 0.0` if neutral else `+0.5` home / `−0.5` away; `ridge_lam = 12.0`, `pen[0] = 1e-6`, `pen[1] = 1.0`; within-season exponential decay `hl_days = 60.0`; offseason reset of `G, rhs` to zero).
- Strictly causal day-level ordering: at the start of day `d` (before incorporating any day `d` games), if `G[0,0] > 1.0` the ridge solves with prior `0.45 * (prev_off, prev_def)` (else uses `0.45 * (prev_off, prev_def)` directly) and mean-centers `off` and `def`; after scoring and incorporating day `d` games (`known < day`), whenever `G[0,0] > 50.0`, `(prev_off, prev_def)` is refreshed to the unpriorized current-season solution (acting as a `0.45×` carryover across offseasons and mild lagged prior within season).
- Non-additive style matchup feature (positive when home shoots high 3P rate against an away defense that allows high 3P rate, minus the converse):
  `m_3p = (off[home] * (-def[away]) - off[away] * (-def[home])) / 10.0`
- Entered into Stage 1 with ridge penalty **`V9_PENALTY_M3P = 300.0`**.

### 3. Home-Underdog HCA Asymmetry & 4-Factor Heteroskedastic Platt (`HetPlatt4`)
- Adds one Stage-1 column (`23` Stage-1 columns total, extending `#752`'s `21` columns with `m_3p` and `hca_dog`):
  - `hca_dog = home_ind * min(0.0, nd) / 10.0`, ridge penalty **`V9_PENALTY_HCA_DOG = 100.0`**.
- Stage 2 remains identical to `#752` (single `LC_xORTG` residual column, `years >= 2013`, floor `50` games, `PENALTY_LC_XORTG = 250.0`).
- Extends `#752`'s hardened `HetPlatt3` (`gtol = 1e-6`, `ftol = 1e-10`, `grad_tol = 1e-3`, `l2_c = 5.0` via inherited `V8_HET_PLATT_L2`, `clip_scale = 0.50`, `years < season`, floor `200` games) to **`HetPlatt4(z_inj, z_late, z_pace, z_early)`**, adding:
  - `z_early = exp(-(team_game_num - 1.0) / 8.0)`.

### 4. Clean `Return-EB-v6` Minutes Engine (Candidate 2)
- Identical to `#750`/`#752`'s `Return-EB-v5` minutes (`blowout_scale = 30.0`, `cap = 40.0`, `prior_n = 50.0`, `reason_shrink_n0 = 20.0`, roster departures/arrivals, `SameDayConflict` neutral sentinel, era-invariant intraday trajectory) except for the final minute-deficit pre-allocation (`allocate_capacity_height`):
  - Retains only strictly positive-weight active players (`pos = {p: w for p, w in weights.items() if w > 0.0}`, matching `v4.allocate_capped`'s exclusion of `<= 0` weights, with no added scrub floor).
  - When `sum(pos.values()) < 240.0`, `deficit = 240.0 - sum(pos.values())` is redistributed using headroom capacity `max(0.0, 40.0 - w_p)^1.0` (`V9_CAP_ALPHA = 1.0`) and causal static height similarity (`V9_HEIGHT_BETA = 0.5`, `V9_HEIGHT_SIGMA = 3.5` inches):
    - For each absent/uncertain player `q` with expected lost minutes `out_weights[q] = est_w * (1.0 - play_prob)` (`out_tot > 0.0`), share score for active player `p` is `w_p * max(0.0, 40.0 - w_p) * ((1 - 0.5) + 0.5 * exp(-((h_p - h_q) / 3.5)^2))` (kernel defaults to `1.0` if either player's causal height is missing), allocating `deficit * (out_weights[q] / out_tot) * (score_p / sum_scores)`.
    - When `out_tot == 0.0`, `deficit` is allocated proportional to `w_p * max(0.0, 40.0 - w_p)`.
    - Final minutes are normalized via `v4.allocate_capped({p: pos[p] + bonus[p]}, cap=40.0)`.

## Prespecified Candidates (DEV Selection on `2021–23`, `N = 2,460`)

1. **`v9_eb5_bpm2_phys`**: `#750`/`#752` `Return-EB-v5` minutes + 82f BPM2/HW/Age `xSPM` + `m_3p` + `hca_dog` + `HetPlatt4`.
2. **`v9_eb6_bpm2_phys`**: Identical, replacing `Return-EB-v5` minutes with Clean `Return-EB-v6` minutes.

### Development Selection Rules (14 Checks — All Required)
A candidate is eligible iff all 14 checks pass on DEV (`2021–22` and `2022–23`):
1. `beat_2021_rotation`: 2021–22 RMSE `< rotation`
2. `beat_2022_rotation`: 2022–23 RMSE `< rotation`
3. `beat_pooled_v3_740`: pooled RMSE `< v3_740`
4. `beat_pooled_v3_742`: pooled RMSE `< v3_742`
5. `beat_pooled_v4_744`: pooled RMSE `< v4_744`
6. `beat_pooled_v6_748`: pooled RMSE `< v6_748`
7. `beat_pooled_v7_750`: pooled RMSE `< v7_750`
8. `beat_pooled_v8_752`: pooled RMSE `< v8_752`
9. `within_2021_drift_vs_752`: 2021–22 RMSE `<= v8_752 + 0.025`
10. `within_2022_drift_vs_752`: 2022–23 RMSE `<= v8_752 + 0.025`
11. `pooled_ci_below_zero_vs_rotation`: weekly-clustered 95% CI upper bound `< 0` vs `rotation` (10,000 draws, seed 535)
12. `pooled_ci_below_zero_vs_v3_740`: weekly-clustered 95% CI upper bound `< 0` vs `v3_740`
13. `log_loss_beats_752`: pooled win log loss `< v8_752`
14. `bias_ok`: pooled `|margin_bias| <= 0.50` and `|win_bias| <= 0.015`

Among eligible candidates, select the lowest pooled DEV RMSE (tie-break by lowest pooled win log loss).

### Stress Decision Rule (Identical to `#740`/`#742`/`#744`/`#748`/`#750`/`#752`)
Evaluated once on Gold (`2023–25`, `n = 2,455`) and Silver (`2025–26`, `n = 1,225`) via `evaluate_three_control_decision`:
- Must clear all 6 hurdles against all 3 primary controls (`ten`, `ten_return`, `matched`) on both Gold and Silver (36/36 flags):
  - `support >= 0.95`
  - `delta_rmse <= -max(0.05, 0.01 * control_rmse)`
  - weekly-clustered 95% CI upper bound `< 0.0` (10,000 draws, seed 535)
  - `win_log_loss <= control_win_log_loss + 0.001`
  - `|margin_bias| <= 1.0`
  - `|win_bias| <= 0.02`
- Parity guards (fail-closed in `run_stress`): full non-commit manifest match; DEV forecast parity within `1e-9` across all 8 models (`rotation`, `v3_740`, `v3_742`, `v4_744`, `v6_748`, `v7_750`, `v8_752`, `candidate`); DEV minute parity within `1e-12` on `return_eb_v4_748`, `return_eb_v5`, and `return_eb_v6`.
- Post-seal `#671` closing-line comparison is isolated (`diagnostic_only: true`, lines SHA-256 `322bfd8c…`).
