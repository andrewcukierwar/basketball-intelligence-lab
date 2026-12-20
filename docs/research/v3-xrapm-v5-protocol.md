# Issue #746 Protocol — Age-Adaptive Prime-Horizon `v3-xRAPM-v5` & Competitive-Leverage `Return-EB-v4` Minutes

**Status**: Prespecified before development lock or Gold/Silver scoring · **Tier**: `retrospective_exposed` · **Parent**: [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723) · **Issue**: [#746](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/746)

## Provenance and exposure caveat

All historical seasons evaluated here (`2021–22` & `2022–23` development; `2023–24` & `2024–25` Gold; `2025–26` Silver) were previously inspected in M11, `#686`, `#729`, `#740`, `#742`, and `#744`. All inputs are identical to `#744` — zero new external datasets are introduced — and every local parquet, archive, and manifest (`#669` injury ledger, `panel-cache-v2`, `shotdetail`, `team_game_logs`, `player_game_logs`, `matchups-v2-reviewed`, `nba-draft-2026-12-07`, `player-age-v2`, `pre-nba-674`, `synergy-673`, and `features-v2-1-audited`) is verified by fail-closed SHA-256 pins before reading. Because the local tables are retrospective and the stress seasons have been exposed across prior `#723` iterations, this experiment carries `tier = "retrospective_exposed"` and `prospective_claim = false`. No market odds or closing lines (`#671`) inform training, calibration, tuning, or selection; the closing-spread diagnostic runs strictly after `decision.json` and `predictions.json` are sealed and hashed.

## Components

### 1. Competitive-Leverage `Return-EB-v4` strictly-causal minutes (`src/bil/models/sub13_v5.py`)
Extends `#744`'s `Return-EB-v3` minutes (`prior_n = 50.0`, `n0 = 20.0`, `cap = 40.0`, recovery ramp `0.80`, minimum recovery average `8.0` min, lookback `450` days, report-verified DNP-CD separation) with one targeted physical refinement:
- **Blowout-deweighted conditional minutes**: When averaging a player's up-to-5 most recent strictly-prior positive-minute team games (`cond_m`) and up-to-10 most recent strictly-prior cross-team regular-season positive-minute games (for long-term returner / newly-active recovery), each strictly-prior game `g_prev` (`dt < g.day`) is weighted by its competitive leverage weight `w(g_prev) = 1.0 / (1.0 + (|margin(g_prev)| / 16.0)^2)` (defaulting `|margin| = 10.0` if a prior game ID is absent from the game margin map). This prevents 25+ point blowout garbage time from artificially depressing starters' projected minutes or inflating deep-bench scrubs.
- Every lookup strictly requires `dt < g.day`, and EB updates strictly require `known_ord < day_ord`.

### 2. Age-Adaptive Prime-Horizon `v3-xRAPM-v5` player suite (`src/bil/models/sub13_v5.py`)
Extends `#744`'s `v3-xRAPM-v4` (identical 65-feature `xSPM` design matrix, identical SHA-256-verified `panel-cache-v2` 3-target sparse weekly Gram blocks `y_luck_pp100` / `y_pp100` / `y_blend50`, identical `spm_penalty = 50000.0`, identical active-player weekly solve with context ridge `1e-6` intercept / `10.0` context columns, identical 15th-percentile net cold priors and `/ 48.0` aggregation, identical `#691`-compliant `numpy.linalg.cholesky` + `scipy.linalg.solve_triangular` solver, and fail-closed nonfinite slot check) with **Age-Adaptive Regularization & Uncapped Slow Prime-Horizon Decay**:
- **Uncapped slow multi-year temporal decay**: `day_hl = 3200.0` days, `season_decay = 0.97`, and no 6-season hard truncation (`max_season_age = None`, vs `day_hl = 700.0`, `season_decay = 0.80`, and `XRAPM_MAX_SEASON_AGE = 6` in `#744`), so all completed seasons from `2014–15` onward contribute smoothly for stable prime veterans.
- **Age-adaptive prior shrinkage multiplier `mult(i, cutoff)`**: At each weekly `cutoff`, for each active player `i` with a known birthdate in `player-age-v2` (`age = (cutoff - birth_ord) / 365.25`):
  - **Young risers (`age < 23.5`)**: `mult = 1.0 + 4.0 * (23.5 - age) / 4.0`, pulling rapidly evolving young players strongly toward their fast-updating current-season `xSPM` prior rather than stale rookie possessions.
  - **Declining veterans (`age > 31.0`)**: `mult = 1.0 + 3.5 * min(6.0, age - 31.0) / 5.0`, pulling aging veterans strongly toward their current-season `xSPM` prior rather than stale prime possessions.
  - **Prime players (`23.5 <= age <= 31.0`)**: `mult = 0.25` (a deliberate piecewise step from `1.0` at the `23.5` and `31.0` boundaries), applying `lam_o_eff = 4000.0 * 0.25 = 1000.0` and `lam_d_eff = 5000.0 * 0.25 = 1250.0` so prime players' low-bias multi-year possession RAPM is maximally orthogonal to box-priored `Core6`.
  - **Missing birthdate**: defaults conservatively to `mult = 1.0` (`lam_o = 4000.0`, `lam_d = 5000.0`).
- **Warm history & O/D asymmetry**: Identical to `#744` — averages the three weekly `off` and `def` maps first, computes 15th-percentile cold priors, and aggregates `warm_v5_net` (`2016..last_season`) and `warm_v5_od_asym` (`2016..last_season`) using `(m / 48.0)` (`project_minutes` for `2016..2020` and `Return-EB-v4` minutes for `2021+`).

### 3. Unified consensus head (`fit_v4_consensus_head`, reused identically from `#744`)
- Warm `2016–2020` Stage-1 replacement (`warm_v5_net`), warm O/D asymmetry (`od_pen = 300.0`), consensus `slope_hl_days = 250.0` with `w684 = 0.0`, Stage-2 walk-forward `LC xORTG` SRS residual (`2013+`, penalty `250.0`, floor `50` games), and prior-seasons Platt probability calibration (`years < season & known < cutoff`, floor `200` games).

## Prespecified development candidates (`2021–22` & `2022–23`)

Two prespecified candidates are screened strictly on development (`2021–22` & `2022–23`, 2,460 games) against `Rotation + Return`, `#740` (`v3_740`), `#742` (`v3_742`), and `#744` (`v4_744`):

1. **`v5_fambal50_age`**: 50% `Core6` (`1/12` each) + 50% `v3-xRAPM-v5` (`0.15` `v3_xrapm_luck`, `0.15` `v3_xrapm_actual`, `0.10` `v3_xrapm_blend50`, `0.10` `v3_xspm_prior` — identical arm weights to `#744`), `Return-EB-v4` minutes, `Warm v5` + `Warm O/D`.
2. **`v5_fambal60_age`**: 40% `Core6` (`0.40/6` each) + 60% `v3-xRAPM-v5` (`0.18` `v3_xrapm_luck`, `0.18` `v3_xrapm_actual`, `0.12` `v3_xrapm_blend50`, `0.12` `v3_xspm_prior`), `Return-EB-v4` minutes, `Warm v5` + `Warm O/D`.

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

Identical three-control gate to `#740`, `#742`, and `#744` (`evaluate_three_control_decision`), run once on the dev-locked candidate with fail-closed `1e-9` dev-to-stress parity:
- On **both** Gold (`2023–25`, 2,455 games) and Silver (`2025–26`, 1,225 games), against **all three** controls (`Original Ten`, `Ten + Return`, `Ten + Return-EB`):
  - both-team support `>= 0.95`;
  - point RMSE improvement `>= max(0.05, 0.01 * control_rmse)`;
  - weekly-clustered paired 95% CI upper bound `< 0` (`10,000` draws, seed `535`);
  - win log loss `<= control_win_log_loss + 0.001`;
  - `|margin_bias| <= 1.0` and `|win_bias| <= 0.02`.
- Passing all hurdles yields `offline_advance`; failing any hurdle yields `retain`. Additional diagnostic contrasts are reported against `Rotation + Return`, `#740`, `#742`, `#744`, and (strictly post-seal in an isolated command) `#671` closing spreads (`322bfd8c…`).
