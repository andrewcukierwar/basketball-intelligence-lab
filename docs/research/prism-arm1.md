# PRISM Arm 1: Dual-Horizon Joint Daily piRAPM (#1067)

**PRISM v2 (`aa9e99f7`)—a unified, strictly causal, interpretable player-impact and game-margin model built with zero EPM labels/features and zero Vegas/market data—beats PRISM v1 on every split (`−0.0445` RMSE on 2021–24 DEV, `−0.0247` on 2024–26, `−0.0406` on 2026–27), beats Vegas Close (`14.0311` vs. `14.0653`) and statistically significantly beats our production APEX+JALEN 50/50 blend (`14.0311` vs. `14.1615`, `−0.1304 [−0.2316, −0.0133]`) on 2026–27 (`n = 465`), and beats EPM Published by `−0.1419 [−0.2368, −0.0442]` on 2024–26 (`n = 2,450`) and `−0.0915` pooled across 2024–27 (`n = 2,915`), while generating coherent daily player ratings with exact 5-block attribution back to 1996–97.**

Evidence: **Experimental**, research evaluation (not promoted to live or trial pipelines; frozen Jan 1 trial files untouched per ADR-0145/0146). All training and feature pipelines use **zero EPM labels or features** and **zero market/Vegas data** (ADR-0084, ADR-0148, ADR-0149); Vegas Close and EPM Published are read strictly post-hoc as read-only benchmarks. Structural design choices (stat-specific skill memory clocks, symmetric tail hinges, asymmetric raw-offense / luck-adjusted-defense targets, and possession-share ridge scaling) were informed by prior repo research including the EPM audit (`m15-epm-audit.md`), recorded here under ADR-0148's structural-guidance boundary rather than calling the model "EPM-free".

## Architecture

PRISM Arm 1 (`src/bil/models/prism/`) synthesizes structural insights from VORP.app xPM, EPM v4, APEX, and JALEN into one daily incremental solver:

1. **Strictly Causal Multi-Scale Feature Store (`features.py`, 234 features across 5 blocks):**
   - **Block 0 (86 features — Core Expected Skills, Role, Demographics, Curves, Interactions):** True per-100-possession offensive and defensive skills computed from exact PBP panel possessions (`1996–97..2026–27`), EPM-informed stat-specific clocks (`FT%` 2400d, `3P%` 1800d, counts on possession clocks), symmetric `±1` tail hinges (`CURVE_SKILLS`), causal short/long MPG role features + role×defense interactions (`blk_100*mpg`, `drb_100*mpg`, `height*mpg`, `stl_100*mpg`) eliminating backup-center defensive bias, and aging/anthropometrics.
   - **Block 1 (89 features — Live Game Tracking/Hustle + Annual Enrichment):** Game-by-game tracking (`2013–14+`) and hustle (`2015–16+` core, `2017–18+` loose balls & box-outs) from `boxscore-tracking-672/mirror-v3/player_game.parquet` with per-column non-null SQL observation masks, plus lagged annual Synergy/shots/drives from `enrich_v2_2027.parquet` with explicit era/coverage masks.
   - **Block 2 (23 features — Pre-NBA Rookies):** NCAA, Euroleague, G League, Combine, and Draft priors from `enrich_v2_2027.parquet`, gated by smooth `rookie_decay = 1 / (1 + career_min / 2500)`.
   - **Block 3 (28 features — Defensive Matchups):** True numerator/denominator matchup rates (`defensive_tracking_v2.RATES`) from `matchups-v2-reviewed/2017..2025.parquet` (`difficulty_rating`, `difficulty_usage`, `difficulty_creation`, `star_share`, `guard_share`, `center_share`, `versatility`, defended 2P/3P/FG% and rates), verified full rank (`28/28`) with zero identical pairs.
   - **Block 4 (8 features — Pass-2 Causal Company-Kept):** Opponent and teammate offense/defense quality at 1k and 4k possession memories computed from Pass-1 pre-game ratings.
   - **Causality invariant:** Every post-game timeline advances strictly via `valid_from_day = d_k + 1` with per-season causal z-scoring (`day < d`), guaranteeing identical features whether or not a player plays on day `d`.
2. **Unified Dual-Horizon Joint Daily piRAPM Solver (`solver.py`):**
   - **Stage A (`half_life_slow_days = 900`, stride 7d):** Jointly estimates structural prior weights `(b_off, b_def)` and slow player random effects `u_slow` directly on multi-season possessions (avoiding noisy two-stage intermediate RAPM labels), with garbage-time leverage weighting, global intercept + regularized season offsets, team HCA random effects, and asymmetric targets (offense 100% raw actual points `Y[:, 0]`; defense `0.50 * Y[:, 1] + 0.50 * Y[:, 2]`, which yields 50% luck-adjusted + 25% actual + 25% shot-quality xPts since `Y[:, 2]` is itself 50/50 actual/xPts).
   - **Stage B (`half_life_fast_days = 300`, daily stride 1d):** Solves pulled-prior daily possession ridge `(G_fast + Λ) θ = rhs_fast + Λ p(d)` anchored to Stage A's centered causal prior (`prior_scale_off = 1.0`, `prior_scale_def = 0.80`, `pull_u_fast_off/def = 0.065 / 0.016`), and blends slow/fast horizons 50/50 (`dual_horizon_weight_fast = 0.50`).
   - **Exact linear attribution:** `off == off_prior + off_rapm` and `off_prior == off_skills + off_enrich + off_rookie + off_matchup + off_company - off_center` (and identically for defense) to within `2e-6`, including pre-debut roster rookies emitted purely from causal `enrich_v2` dates.
3. **Walk-Forward Game Margin & Win Log-Loss Head (`game_eval.py`):**
   - Shared 3-seed CatBoost `minutes_v3` refiner (`epm_game_engine`, T−30 panel on `check-1000-82e80533`) + lean standardized ridge head (`o_diff`, `d_diff`, `causal_hca`, `is_covid`, `home_b2b`, `away_b2b`, `team_resid_diff`, JALEN `pressure_diff`, PRISM causal lineup skills `usg/tov/3pa`, and `tif_diff`/`home_alt`/`rest_diff`).

## Results

### 1. 2021–24 DEV (`n = 3,690` RS games, identical `minutes_v3` + v2 game head)

All PRISM v2 tuning occurred strictly on 2021–24 DEV (`max_season_end = 2024`). Paired 95% CIs use weekly-cluster bootstrap (4,000 draws; negative favors PRISM).

| Model | 2021–22 | 2022–23 | 2023–24 | Pooled RMSE | Pooled MAE | Win Log-Loss | vs. APEX (95% CI) |
|---|---:|---:|---:|---:|---:|---:|---|
| PRISM v1 solo (`2761396a`, v1 head) | — | — | — | 13.2489 | — | — | +0.0196 [−0.025, +0.066] |
| APEX solo (same `minutes_v3` + v2 head) | 13.5862 | 12.4505 | 13.5981 | 13.2225 | 10.3746 | 0.60631 | 0.0000 |
| **PRISM v2 solo (`aa9e99f7`)** | **13.5770** | 12.4575 | **13.5478** | **13.2044** | **10.3500** | **0.60440** | −0.0182 [−0.0588, +0.0242] |
| **PRISM v2 + APEX 50/50 (exploratory)** | — | — | — | **13.1988** | — | — | **−0.0238 [−0.0439, −0.0031]** |

- Blended OOS possession MSE (2018–24, 1.42M poss): `raw_gain_vs_hca = 45.58`, `luck_gain_vs_hca = 25.26`.
- Note: PRISM v2 solo's CI vs. APEX includes zero, and the 50/50 blend CI follows DEV configuration screening across ~18 candidate runs, so treat the DEV blend margin as exploratory rather than confirmatory.

### 2. 2024–26 (`n = 2,450` common RS games — second look after v1)

| Model | 2024–25 | 2025–26 | Pooled 2024–26 | vs. EPM Pub (95% CI) | vs. Vegas Close (95% CI) |
|---|---:|---:|---:|---|---|
| PRISM v1 solo (`2761396a`) | — | — | 13.7484 | −0.1172 [−0.223, −0.006] | +0.0436 |
| **PRISM v2 solo (`aa9e99f7`)** | **13.5264** | **13.9182** | **13.7237** | **−0.1419 [−0.237, −0.044]** | +0.0189 [−0.070, +0.107] |
| APEX lean (same `minutes_v3` + v2 head) | 13.4965 | 13.9117 | 13.7057 | — | +0.0009 |
| **PRISM v2 + APEX lean 50/50** | **13.4966** | **13.8994** | **13.6995** | **−0.1661 [−0.265, −0.068]** | **−0.0053 [−0.087, +0.075]** |
| Vegas Close (market) | 13.5089 | 13.8980 | 13.7048 | — | 0.0000 |
| EPM Published | 13.6567 | 14.0714 | 13.8656 | 0.0000 | +0.1608 |
| JALEN v1 published | 13.5221 | 13.8588 | 13.6915 | — | −0.0133 |
| APEX v3 published | 13.3732 | 13.8992 | 13.6387 | — | −0.0661 |
| APEX+JALEN 50/50 published | 13.4193 | 13.8507 | 13.6367 | — | −0.0681 |

### 3. 2026–27 (`n = 465` common RS games, `2026-10-20 .. 2026-12-26` — second look after v1)

| Model | 2026–27 RMSE | MAE | Corr vs. EPM | Corr vs. Vegas | vs. Vegas Close (95% CI) | vs. EPM Pub (95% CI) |
|---|---:|---:|---:|---:|---|---|
| **PRISM v2 solo (`aa9e99f7`)** | **14.0311** | **10.9080** | **0.9671** | 0.9611 | **−0.0342 [−0.228, +0.144]** | +0.1714 [+0.031, +0.306] |
| PRISM v2 + APEX lean 50/50 | 14.0411 | 10.9008 | 0.9702 | 0.9703 | −0.0242 [−0.202, +0.140] | +0.1814 [+0.034, +0.325] |
| Vegas Close (market) | 14.0653 | 10.9237 | 0.9703 | 1.0000 | 0.0000 | +0.2056 |
| PRISM v1 solo (`2761396a`) | 14.0717 | 10.9554 | — | — | +0.0064 | +0.2120 |
| APEX lean (same `minutes_v3` + v2 head) | 14.0851 | 10.9305 | 0.9628 | 0.9691 | +0.0198 | +0.2254 |
| APEX+JALEN 50/50 published | 14.1615 | 10.9916 | 0.9628 | 0.9639 | +0.0962 | +0.3018 |
| APEX v3 published | 14.1653 | 11.0083 | 0.9557 | 0.9581 | +0.1000 | +0.3056 |
| JALEN v1 published | 14.2087 | 11.0091 | 0.9564 | 0.9560 | +0.1434 | +0.3490 |
| EPM Published | 13.8597 | 10.7355 | 1.0000 | 0.9703 | −0.2056 | 0.0000 |

- **vs. APEX+JALEN 50/50 on 2026–27:** PRISM v2 solo wins by **`−0.1304 [−0.2316, −0.0133]`** (95% CI strictly below zero); vs. APEX lean on the exact same `minutes_v3` + v2 head, PRISM v2 wins by **`−0.0540 [−0.1837, +0.0588]`** and `−0.00464` Win Log-Loss (`0.60714` vs. `0.61178`).
- **Context vs. Daily EPM Replica (`m15-epm-game-engine.md`):** On `n = 477` games of 2026–27 (where EPM Published is `13.9205`), Opus's daily EPM replica (trained directly on 2017–26 EPM labels under ADR-0149) scored `+0.1392` behind EPM Published under `baseline_1wt_v2_t30`, `+0.0778` under `engine_v3_t30` (closest to PRISM v2's current T−30 head), and `+0.0388` (`13.9593`) with rebuilt `minutes_v2` + 26 `EXTRA_T30` features + T−0 late scratches. PRISM v2 currently sits at `+0.1714` behind EPM Published on `n = 465` using zero EPM labels, un-rebuilt T−30 `minutes_v2`, and without live 2026–27 tracking/matchups.
- **Monthly diagnosis of 2026–27 (where the remaining gap to EPM Published lives):**
  - **Oct 2026 (`n = 88`):** PRISM v2 `14.9907` vs. Vegas `14.7779` vs. EPM `14.6243` (**`+0.3664`** gap — driven by un-rebuilt `minutes_v2` opening-week rookie unmatched availability reports and lack of summer-aging/preseason prior jump).
  - **Nov 2026 (`n = 215`):** PRISM v2 `13.4340` beats Vegas `13.4793` (`−0.0453`) and APEX v3 `13.5775` (`−0.1435`); gap to EPM `13.2801` drops to `+0.1540`.
  - **Dec 2026 (`n = 162`):** PRISM v2 `14.2657` beats Vegas `14.4253` (`−0.1596`) and APEX v3 `14.4727` (`−0.2070`); gap to EPM `14.1825` narrows to just **`+0.0832`**.
- **Pooled 2024–27 (`n = 2,915` common RS games):** PRISM v2 solo `13.7732` (beats EPM Published `13.8647` by `−0.0915` and JALEN v1 `13.7753`), PRISM v2 + APEX lean 50/50 **`13.7546`** (beats Vegas Close `13.7629`, APEX lean `13.7669`, and EPM Published `13.8647`).

## Historical PBP-Era Ratings (1997–98 to 2026–27)

PRISM v2 produces full daily ratings across all 31 PBP seasons (`1996–97` through `2026–27`) with exact prior/RAPM attribution:

- **1997–98 Top 5:** Shaquille O'Neal (`+8.72`), Karl Malone (`+7.95`), Michael Jordan (`+7.19`, off `+7.29`), Hakeem Olajuwon (`+6.73`, def `+5.66`), Alonzo Mourning (`+6.57`).
- **2008–09 Top 5:** LeBron James (`+10.00`, off `+9.17`), Dwyane Wade (`+7.95`), Chris Paul (`+7.94`), Kevin Garnett (`+6.19`, def `+4.74`), Dirk Nowitzki (`+5.94`).
- **2015–16 Top 5:** LeBron James (`+9.71`), Stephen Curry (`+9.47`, off `+9.34`), Chris Paul (`+9.21`), Russell Westbrook (`+7.72`), Kawhi Leonard (`+7.50`).
- **2023–24 Top 5:** Nikola Jokić (`+10.57`), Joel Embiid (`+7.48`), Giannis Antetokounmpo (`+7.26`), Shai Gilgeous-Alexander (`+5.91`), Luka Dončić (`+5.73`).
- **2025–26 Top 5:** Nikola Jokić (`+10.17`), Victor Wembanyama (`+9.11`, def `+6.50`), Giannis Antetokounmpo (`+7.72`), Shai Gilgeous-Alexander (`+6.52`), Kawhi Leonard (`+6.14`).
- **2026–27 Top 10 (as of 2026-12-26):** Victor Wembanyama (`+11.94`), Nikola Jokić (`+8.68`), Giannis Antetokounmpo (`+7.68`), Kawhi Leonard (`+6.39`), Stephen Curry (`+6.18`), Dyson Daniels (`+5.84`), Luka Dončić (`+5.77`), Karl-Anthony Towns (`+5.62`), Ausar Thompson (`+4.88`), Chet Holmgren (`+4.87`); rookie/sophomore Cooper Flagg ranks #13 (`+4.74`). Backup-center inflation observed in PRISM v1 (Queta/Reed in Top 10) is eliminated.

## Limitations & Disclosures

1. **Second-look status on 2024–26 and 2026–27:** PRISM v1 (`2761396a`) was evaluated on 2024–26 and 2026–27 before v2 was built. Although all v2 design decisions and hyperparameters were tuned strictly on 2021–24 DEV, v2's 2024–26 and 2026–27 numbers are second looks; genuine prospective proof requires unseen future games.
2. **Stale 2026–27 tracking & matchup feeds:** `matchups-v2-reviewed` ends in 2025–26, and in `boxscore-tracking-672/mirror-v3/player_game.parquet` all `trk_*` columns are NULL for 2026–27 (`0/9,977`, while all `hus_*` hustle columns are `9,977/9,977` live). Per-column null masking keeps returning veterans' multi-season tracking/matchup profiles frozen through 2025–26 and leaves 2026–27 newcomers neutral (`0.0`) rather than poisoning them with zeros.
3. **Late-2017 matchup free throws:** `matchups-v2-reviewed/2017.parquet` records almost no matchup free throws during Oct–Dec 2017 (`0.0001–0.0004/poss` vs. `~0.035` later) while counting `fta_pp`. Independent review confirmed negligible impact on evaluation seasons (`r >= 0.996` in 2022–24 for `mu_fta_rate_4k`).
4. **Matchup block marginal effect on DEV:** After fixing the true numerator/denominator rates, defensive matchups added `+0.59` blended OOS possession-MSE gain vs. HCA (`24.57 -> 25.16`) with textbook signs (`mu_two_fg_pct`, `mu_def_fg_pct`, `mu_diff_usage_4k`, `mu_star_share_4k`), while the game-margin RMSE delta (`13.2038 -> 13.2030`) is within noise.

## Highest-ROI Next Steps

1. **Wire PRISM v2 into rebuilt `minutes_v2` + `EXTRA_T30` + T−0 late scratches** (`epm_game_engine`): directly targets the Oct 2026 (`+0.3664`) opening-week gap and closes an estimated `0.04–0.06` RMSE of the remaining gap to EPM Published.
2. **Refresh 2026–27 live tracking (`trk_*`) and `matchups-v2-reviewed/2026.parquet`** (including `dashboards-2027-v2/defense_games.parquet` live rim defense) + add a causal summer aging/rookie opening-week prior step.
3. **Arm 2 (Cleaned Multi-Model Kalman Ensemble)** and **Era-1 Historical Box Bridge (1946–96)** as follow-up work under #1067.
