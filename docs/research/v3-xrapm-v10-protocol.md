# M12 v3 Iteration 9 (`#756`, `v3-xRAPM-v10`) — Prespecified Evaluation Protocol

- **Issue:** `#756` (parent `#723`; builds directly on merged `#754` / PR `#755` `v3-xRAPM-v9`)
- **Tier:** `retrospective_exposed` (`prospective_claim: false`; Gold `2023–25` and Silver `2025–26` remain exposed stress sets; `#671` closing-line comparison is isolated and `diagnostic_only: true`).
- **Frozen controls reproduced identically:** `v9_754` (`v9_eb6_bpm2_phys`), `v8_752`, `v7_750`, `v6_748`, `v4_744`, `v3_742`, `v3_740`, `rotation` (`#729`), plus `#536` `ten`, `ten_return`, and `matched` (Ten + Return-EB).

## Prespecified Architecture (`v3-xRAPM-v10`)

All inherited `#754` `v3-xRAPM-v9` inputs, pins, `Return-EB-v6` minutes (`cap_alpha = 1.0`, `height_beta = 0.5`, `height_sigma = 3.5`), Gram blocks, playoff possessions (`w_po = 1.0`), hierarchical team random-effect ridge (`team_lam = 10,000.0`), player ridges (`lam_o = 4,000.0`, `lam_d = 5,000.0`), decay constants (`season_decay = 0.80`, `day_hl = 700.0`, `max_season_age = 6`), `#691` numpy Cholesky solver (`_cho_solve_691`), Stage-1 base 23 columns (including `m_3p` `pen = 300.0` and `hca_dog` `pen = 100.0`), Stage-2 `LC_xORTG` (`years >= 2013`, floor `50`, `PENALTY_LC_XORTG = 250.0`), and `HetPlatt4` (`l2_c = 5.0`, `gtol = 1e-6`, `ftol = 1e-10`, `grad_tol = 1e-3`, `clip_scale = 0.50`, `years < season`, floor `200`) are preserved identically, with three strictly-causal additions:

### 1. External Free Strictly-Causal 3rd Family (`sdv_current_impact`)
- **Source & SHA-256 Pins (`SDV_CURRENT_IMPACT_SHA256`):** 14 public parquets from `sportsdataverse/sportsdataverse-data` release `nba_current_impact` (`nba_current_impact_{2013..2026}.parquet`), stored under `data/raw/sdv-current-impact-756/` and SHA-256 verified before every read (recorded in `provenance()`).
- **Upstream Causality Audit (Verified in Producer Source Code):**
  - Producer: `sportsdataverse/hoopR-nba-stats-data` (`prior_informed.py`, `models/box_prior_v2.json`) and `sportsdataverse/sportsdataverse-py` (`nba_current_impact.py`, `tools/fit_current_impact.py`, BB-D39 sequential possession Kalman filter + walk-forward REML box prior).
  - All 4 Kalman shock SDs (`entry_sd = 0.983`, `season_sd = 0.417`, `team_sd = 0.026`, `drift_sd = 0.0115`) were fitted strictly on NBA `2007–2013` (`FIT_SEASONS = range(2007, 2014)`).
  - For each season `s`, the `BoxPriorModel` is trained walk-forward strictly on `1997 .. s - 1` and scored on strictly prior 365-day box windows before `as_of`.
  - Forward-only sequential possession Kalman updates produce weekly snapshots `as_of` with `0` rows violating `last_game_date < as_of` across all `213,158` rows (`2013..2026`).
  - *Selection-exposure disclosure:* Upstream's go/no-go release gate evaluated aggregate performance on `2014–2026` (which includes Gold and Silver), though no Kalman shock SDs or box-prior weights were tuned on `2014+`; this matches our `retrospective_exposed` (`prospective_claim: false`) tier. `v10` reads strictly `o_current_impact` and `d_current_impact` (not `prior_weight` or SD columns).
- **DEV Isolation & Fail-Closed Loader (`load_causal_sdv_current_impact`):**
  - Loads strictly `end_yr in range(2013, max_season + 2)` (DEV `max_season = 2022` loads `2013..2023`; Stress `max_season = 2025` loads `2013..2026`).
  - Fails closed on any SHA-256 mismatch, `season != end_yr`, duplicate `(player_id, as_of)`, `last_game_date >= as_of`, or null/non-finite `o_current_impact` / `d_current_impact`.
  - For each snapshot date `as_of`, computes snapshot-level 15th-percentile cold fallbacks `cold_net = percentile_15(o + d)`, `cold_o = percentile_15(o)`, `cold_d = percentile_15(d)`.
- **Causal Game Projection (`compute_sdv_ci_slot_and_od`):**
  - For every game `g`, selects the latest snapshot with `as_of <= g.day` (`bisect_right(dates, g.day.toordinal()) - 1`; combined with `last_game_date < as_of`, strictly excludes game-day and future games).
  - Aggregates team `ho`, `hd`, `hn` and `ao`, `ad`, `an` via `/48.0` minute weighting (using `Return-EB-v6` minutes for `games_18_plus` and `project_minutes(index_warm, ...)` for pre-2018 games; unknown players receive `cold_o`, `cold_d`, `cold_net`).
  - Feeds `sdv_current_impact` (`hn - an`) as the 11th arm into `consensus_netdiff` (`w684 = 0.0`, `slope_hl_days = 250.0`) with **3-family consensus weights (`V10_3FAM_WEIGHTS`)**:
    - `Core6` (`6` arms): `0.25 / 6` each (`family total = 0.25`)
    - `v10_xRAPM` (`4` arms: `v3_xrapm_luck`, `v3_xrapm_actual`, `v3_xrapm_blend50`, `v3_xspm_actual`): `0.50 / 4` each (`family total = 0.50`)
    - `sdv_current_impact` (`1` arm): `0.25` (`family total = 0.25`)

### 2. Asymmetric O/D `xSPM` Ridge + Unit-SD Rescaling on BPM2/Anthropometric Interactions
- Rescales the 8 low-variance interaction columns appended to the 82-feature `xSPM` design matrix in `#754` before fitting `xSPM` (fixed scales chosen from strictly-DEV `<= 2022` feature SDs of `~0.05–0.12` for `cols 74..77` and `~0.35–0.45` for `cols 78..81` so they enter the ridge penalty on comparable ~unit-SD footing):
  - `cols 74..77` (4 BPM2 box interactions) multiplied by **`V10_BPM2_INTERACT_SCALE = 8.0`**
  - `cols 78..81` (4 height × box interactions) multiplied by **`V10_HEIGHT_INTERACT_SCALE = 2.5`**
- Replaces `#754`'s uniform `50,000.0` `xSPM` penalty with asymmetric O/D penalties in the exact same coupled `(9 + 2*k_feat)` joint possession-level `xSPM` solve (solved with `v4._cho_solve_691`; context penalty `10.0`, intercept `1e-6`, feature col 0 penalty `1e6` for both O and D):
  - **`V10_XSPM_PEN_O = 15,000.0`** (offense)
  - **`V10_XSPM_PEN_D = 35,000.0`** (defense)

### 3. Non-Additive Offense × Opponent-Defense Matchup Interaction (`od_prod_diff`)
- Conditional on the two O/D-decomposed families (`v10_xRAPM` and `sdv_current_impact`), their exact relative weight in `V10_3FAM_WEIGHTS` is `0.50 : 0.25 = 2/3 : 1/3` (`V10_CI_OD_WEIGHT = 1.0 / 3.0`).
- For every game `g` in `pool_warm` (`season >= 2016`), blends team O/D ratings as `(ho, hd, ao, ad) = (2/3) * v10_od + (1/3) * sdv_ci_od` whenever a prior `sdv_current_impact` snapshot exists (else pure `v10_od`), and computes:
  `od_prod_diff = (ho * (-ad) - ao * (-hd)) / 10.0`
- Enters Stage 1 as column 24 (`24` Stage-1 columns total; `0.0` for `season < 2016`) with ridge penalty **`V10_PENALTY_OD_PROD = 300.0`**.

## Prespecified Candidates (DEV Selection on `2021–23`, `N = 2,460`)

Both candidates use `Return-EB-v6` minutes, the 3-family consensus (`0.25 / 0.50 / 0.25`), asymmetric unit-scaled `xSPM` (`15k / 35k`), and the unified `(2/3, 1/3)` `od_prod_diff` (`pen = 300.0`), sharing a single weekly Cholesky solve:

1. **`v10_3fam_odp`**: Preserves `#754`-style pure `v10` `warm_v10_net` (`2016–2020`) and pure `v10` `warm_v10_od_asym` (all seasons `>= 2016`, Stage-1 col 14).
2. **`v10_3fam_warm_odp`**: Identical, additionally applying the same conditional `(2/3, 1/3)` `(v10, sdv_current_impact)` blend across all seasons `>= 2016` to both `warm_v10_net` (consumed by Stage 1 on `2016–2020`; overridden by `cons_net` for `2021+`) and `warm_v10_od_asym` (consumed by Stage 1 column 14 on all seasons `>= 2016`, keeping training and serving consistent across eras; falling back to pure `v10` if a prior snapshot is absent).

### Development Selection Rules (15 Checks — All Required)
A candidate is eligible iff all 15 checks pass on DEV (`2021–22` and `2022–23`):
1. `beat_2021_rotation`: 2021–22 RMSE `< rotation`
2. `beat_2022_rotation`: 2022–23 RMSE `< rotation`
3. `beat_pooled_v3_740`: pooled RMSE `< v3_740`
4. `beat_pooled_v3_742`: pooled RMSE `< v3_742`
5. `beat_pooled_v4_744`: pooled RMSE `< v4_744`
6. `beat_pooled_v6_748`: pooled RMSE `< v6_748`
7. `beat_pooled_v7_750`: pooled RMSE `< v7_750`
8. `beat_pooled_v8_752`: pooled RMSE `< v8_752`
9. `beat_pooled_v9_754`: pooled RMSE `< v9_754`
10. `within_2021_drift_vs_754`: 2021–22 RMSE `<= v9_754 + 0.025`
11. `within_2022_drift_vs_754`: 2022–23 RMSE `<= v9_754 + 0.025`
12. `pooled_ci_below_zero_vs_rotation`: weekly-clustered 95% CI upper bound `< 0` vs `rotation` (10,000 draws, seed 535)
13. `pooled_ci_below_zero_vs_v3_740`: weekly-clustered 95% CI upper bound `< 0` vs `v3_740`
14. `log_loss_beats_754`: pooled win log loss `< v9_754`
15. `bias_ok`: pooled `|margin_bias| <= 0.50` and `|win_bias| <= 0.015`

Among eligible candidates, select the lowest pooled DEV RMSE (tie-break by lowest pooled win log loss).

### Stress Decision Rule (Identical to `#740`–`#754`)
Evaluated once on Gold (`2023–25`, `n = 2,455`) and Silver (`2025–26`, `n = 1,225`) via `evaluate_three_control_decision`:
- Must clear all 6 hurdles against all 3 primary controls (`ten`, `ten_return`, `matched`) on both Gold and Silver (36/36 flags):
  - `support >= 0.95`
  - `delta_rmse <= -max(0.05, 0.01 * control_rmse)`
  - weekly-clustered 95% CI upper bound `< 0.0` (10,000 draws, seed 535)
  - `win_log_loss <= control_win_log_loss + 0.001`
  - `|margin_bias| <= 1.0`
  - `|win_bias| <= 0.02`
- Parity guards (fail-closed in `run_stress`): full non-commit manifest match; DEV forecast parity within `1e-9` across all 9 models (`rotation`, `v3_740`, `v3_742`, `v4_744`, `v6_748`, `v7_750`, `v8_752`, `v9_754`, `candidate`); DEV minute parity within `1e-12` on `return_eb_v4_748`, `return_eb_v5`, and `return_eb_v6`.
- Post-seal `#671` closing-line comparison is isolated (`diagnostic_only: true`, lines SHA-256 `322bfd8c…`).
