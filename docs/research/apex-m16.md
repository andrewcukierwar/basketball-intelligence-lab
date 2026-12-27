# APEX (`apex-m16-v1`): Daily Multi-Source Possession, Four-Factor, Matchup, and 1946–2026 Historical Model

**Original** model, **Experimental** result. `retrospective_exposed`, `prospective_claim: false`.
Pre-registration core library freeze commit: `a606306102d57d3098f79fde30d94a478933cf8b` (`feat/m16-apex-model`) · [Locked results JSON](apex-m16-results.json) · [ADR-0142](../DECISIONS.md#adr-0142--apex-daily-multi-source-model-package-and-202426-locked-evaluation-m16)

## Scope, exposure, and hard boundaries

- **Zero `2026-27` data rows ingested (with design-choice exposure disclosure below).** All 13 Phase 3 parquet artifacts stop at `max_season_end = 2026` (`2025-26` Finals, `2026-06-13`), and zero `2026-27` rows entered any training, feature, scaling, or scoring input. `MAX_SEASON_END = 2026` and `require_admissible_season` / `require_admissible_game_id` are defined in `src/bil/models/apex/config.py`, enforced inside `history.py`, and called by the local Stage 3.1–3.3 runners; `ratings.py` and `head.py` themselves do not enforce the ceiling directly (`fit_h2_head` accepts whatever season array its caller passes).
- **Zero market-line leakage.** No market line is read, imported, scaled, or tuned in any training, feature, rotation, rating, or forecast module (`tests/test_market_eval_lineage.py` passes cleanly; `stage31`–`stage33` read zero market files). Closing lines from `data/processed/market-eval-671/v2-38e2fde/lines.parquet` (`season <= '2025-26'`) are read solely by the physically isolated evaluator (`stage34_locked_holdout_eval.py`).
- **Full exposure disclosure (`retrospective_exposed`, `prospective_claim: false`).**
  - **Neither Arm 1 (`APEX Standalone H2`) nor Arm 2 (`JALEN v2`) is unexposed on `2024-25` or `2025-26`, and published `2026-27` repository findings also informed design choices:**
    - While APEX's own DEV fitting/ablation scripts ran on `season_end <= 2024` (`2018-19`–`2023-24`, `7,057` matched RS games), **Arm 1 (`APEX Standalone H2`) inherits upstream feature modules developed or evaluated on later seasons**: `jalen_v2.signals` (developed on `2018-19`–`2024-25`, per [jalen-v2.md](jalen-v2.md)) and 51 `role_982` fast-role/activity features (developed through `2024-25` and selected in `phase2/apex_daily_ratings.py` explicitly citing `#982`'s `−0.038` margin result from `role-982-results.json`, whose `later` pool spans `1,225` games from `2025-26` and `451` games from **`2026-27`**).
    - Similarly, excluding the standalone post-hoc `#974` 2-day shot-clock pressure correction was informed by its published `2026-27` reversal in `pressure-974.md` (cited in `apex_game_dev.py`), while H2 still retains six regularized pressure terms from that feature family (listed under Components below).
    - **Arm 2 (`JALEN v2`)** used `2018-19`–`2024-25` as its design window and previously opened `2025-26` once for its locked test ([jalen-v2.md](jalen-v2.md)), while `JALEN v1` (`joint_context`) remains the deployed live incumbent.
  - **Consequence for future `2026-27` testing:** Although zero `2026-27` data rows entered the pipeline, early `2026-27` repository findings (through December 23, 2026) influenced design selection. Accordingly, a test on `2026-27` games through December 23 would **not** be unexposed; any genuinely prospective `2026-27` evaluation must be restricted strictly to future games played **after** a fresh pre-registration freeze.
- **Scope of the `a6063061` freeze:** Commit `a6063061` froze the tracked core package `src/bil/models/apex/{__init__,config,ratings,head,history}.py` (predetermined `FOUR_FACTOR_RULES`, `step_state_clock`, `PriorStage`, `ScalarKalman`, `fit_h2_head`, `fit_h4_totals`, `combine_two_arm_rs`, `combine_totals`, `history.py`) and `tests/test_apex.py` prior to running Stage 3. The H2 design-matrix assembly/priors, H4 ridge penalties, and Track B LightGBM settings live in the untracked Stage 3 scripts and match the pre-freeze DEV scripts; however, the **H4 online recursion equations in `stage33_apex_forecasts_and_history_2026.py` were re-implemented after `a6063061` (prior to holdout scoring) with different constants** than DEV's `build_totals_and_playoffs.py` (starting pace/ORtg/3PA `96.5/107/26` vs. `97.5/108.5/28`; league update rates `0.004/0.002/0.002/0.002` vs. `0.008/0.004/0.005/0.008`; team pace/ORtg rates `0.06/0.05` vs. `0.065/0.045`; dropping DEV home-court terms, error clipping, and learned playoff shifts). Consequently, **H4 and combined Totals results are not from a pre-registered specification**. SHA-256 digests for all five Stage 3 scripts are recorded below.
- **Primary vs. oracle origin:** `T-30` (`min_t30`, using strictly timestamped pre-tip injury reports with `published_at <= tip_utc - 30 minutes`, 100.0% `official_pdf` in `2024-25` and 99.96% `official_pdf` in `2025-26`) is the primary pregame origin, subject to the 17-game `rotation_2026` fallback disclosed below. `T-0` (`min_t0_fives`) uses postgame #670 appearances as a retrospective stand-in for confirmed starters/inactives and is reported strictly as a secondary **retrospective starter-oracle diagnostic**, never as a primary pregame result.
- **No production or frozen-model changes.** This PR adds `src/bil/models/apex/` and `tests/test_apex.py` as a standalone research package; live `JALEN v1`, `PULSE` (`pulse-freeze-v2.json`, all 72 `code_sha256` entries verified), and daily operational jobs remain untouched.

## Architecture (core package frozen at `a6063061`)

Developed jointly with Astra 6.3 (`codex/gpt-6.3-astra`), which performed Phase 1 forensics, neural/bilinear mechanism testing, and a pre-freeze audit identifying five blockers resolved before `a6063061`:
1. Removed `four_factors.py:43` default coefficients (fitted through `2024-25`) and replaced them with predetermined `FOUR_FACTOR_RULES` (`size = (1, 1, 1, 1)`, shares `(0.55, 0.20, 0.15, 0.10)` offense and `(0.45, 0.10, 0.35, 0.10)` defense).
2. Fixed offseason double-drift in the daily Kalman filter via mutually exclusive `step_state_clock()` (regression-tested in `tests/test_apex.py`).
3. Fixed `game_context.season` start-year convention (`season + 1 AS season_end`), restricted `player_age` (`first_season <= 2026`) and `player_index` (`from_year <= 2025`), and migrated 100% of enrichment lineage to `data/processed/nba-enrich-v2/` (zero `v1` / zero `to_year`).
4. Separated `T-30` primary pregame forecasts from `T-0` retrospective starter-oracle diagnostics.
5. Preserved dynamic attendance/venue HCA treatment rather than subtracting a constant (Astra showed `+0.803` HCA bias in COVID `2020-21`/`2021-22` vs. `+0.040` in the other four DEV seasons).

### Components
- **Arm 1 — APEX Daily Player & Team Kalman Engine (`src/bil/models/apex/ratings.py` + `stage32_apex_daily_2026.py`):**
  - 30 Gold FT-aware possession seasons (`1996-97` through `2025-26`, `4,581` chronological steps: weekly `1996–2004`, true daily `2005–2026`, `2,860` players, `1,400,343` daily pregame snapshots).
  - 5-stage residual-chained causal prior: 44 `bil_xrapm_pure` box features + 11 `jalen_v2` trajectory signals + 51 `role_982` fast-role/activity features + 14 rookie-gated Pre-NBA/Combine/Draft/Euroleague/G League/NCAA features (`1 / (1 + career_min / 2500)`) + 14 curated tracking, hustle, and `pt_defend` features (`nba-enrich-v2`, `boxscore-tracking-672/mirror-v3`, `synergy-ptshot-673/v2`, `shot-clock-946-v1`, `features-v2-2`).
  - Correlated 3-target Kalman filter (actual, shooting-luck-adjusted, xPts-adjusted) + 4 weekly scalar Four-Factor filters reconciled to exact player O/D ratings (`max err = 1.91e-6` float32) + opponent-adjusted team O/D/Pace residuals.
- **Availability & Rotation Engine (`stage31_minutes_v2_2026.py` -> `minutes_v2_2026.parquet`, walk-forward LightGBM):**
  - Causal `P(plays)`, `E[min | plays]`, and `P(starts)` allocated via `sub13_minutes.allocate` to exact `240.0` team minutes using T-30 `injury-unified-v1` status × severity, positional vacated minutes, `preseason-nba-stats-938-v2` Oct warmups, coach top-5/top-7 concentration, two-way `contract-ledger-939-v2` marks, `pick-protections-939-v3`, and `game-context-v4`.
  - DEV (`2019–24`) Half-L1 improved from `35.240` (`shared.minutes`) to `32.216` (`min_t30`) in RS, and `42.395` to `30.489` in Playoffs.
- **Physics-Anchored Four-Factor + 9 Diagonal O×D Matchup Head (`src/bil/models/apex/head.py` + `stage33_apex_forecasts_and_history_2026.py`):**
  - Regular-season + Playoff joint ridge model anchored on `1.0` physics priors for the 8 Four-Factor components (`O/D × Shooting, Turnovers, Rebounding, Free Throws`), team O/D residuals, schedule/rest/travel/altitude/attendance/standings-pressure context, clutch ratings, star concentration, **six regularized `#974`-style pressure terms** (`pressure_late` and `pressure_threes` with 2-day half-life, plus player-level `shot_pressure_load`, `shot_pressure_screens`, `shot_pressure_late`, `shot_pressure_threes` — regularized versions of a feature family whose published standalone `2026-27` result had reversed, moving holdout margins by ~`0.59` pts RMS for the 2-day pair and ~`0.53` pts RMS for the player four), and 9 diagonal Offense × Defense bilinear matchup terms (`iso`, `drives/rim`, `catch_shoot/perim`, `corner_3/perim`, `orb/drb`, `o_tov/deflections`, `pull_up/d_shooting`, `passing/d_tov`, `late_clock/deflections`).
  - Closed-form 50/50 two-player Shapley attribution assigns every matchup interaction and player feature to individual player rows, closing to machine precision (`< 1e-13`) against every predicted game margin and total.
- **Two-Arm Regular-Season Ensemble & Totals (`src/bil/models/apex/head.py`):**
  - **RS Margin & Win Prob (Primary):** `0.50 * H2_T30 + 0.50 * JALEN_v2`, win probability `expit(logit(v2_prob) + 0.12 * (ens_margin - v2_margin))`.
  - **Playoffs:** Standalone `H2_T30` (JALEN v2 does not forecast Playoffs).
  - **Totals:** `0.75 * H4_Physics + 0.25 * H2_Total`, where `H4` uses causal opponent-adjusted Pace/ORtg/DRtg/FTr/3PA, coach pace, and player per-36 box rates.
- **80-Season Historical Player Impact Bridge (`src/bil/models/apex/history.py`):**
  - Unifies Era-1 box-only ridge/Kalman estimates (`1946-47`–`1995-96`, `16,814` player-seasons) with all 30 Gold PBP APEX seasons (`1996-97`–`2025-26`, `20,662` player-seasons) into `37,476` player-seasons with exact Four-Factor O/D decomposition and uncertainty SDs.

### Methods excluded prior to locking
- **Rejected on DEV (`<= 2023-24`):**
  - Rank-3 `tanh` neural matchup network (Astra C2): degraded DEV RS RMSE by `+0.008` and Totals by `+0.064` relative to closed-form diagonal bilinear O×D matchups.
  - GBDT residual head on top of H2: overfit DEV by `+0.015` RMSE.
  - Direct binary logistic win-probability head: degraded DEV Win Log Loss by `+0.0088`.
- **Excluded based on prior repository findings (including `2026-27` evidence):**
  - Standalone post-hoc 2-day shot-clock pressure correction (`#974`): excluded because `pressure-974.md` documented a `+0.053` reversal in `2026-27` (note: H2 still retains six regularized `#974`-style pressure features, as disclosed above).

### Known data/pipeline defects & caveats disclosed
1. **17 holdout games missing from `minutes_v2_2026.parquet` (11 null team IDs + 6 absent rows in `stats-mirror-936-v3/game.parquet`):**
   - `minutes_v2_2026` lacks rows for **17 holdout games**: `11` games have null `home_team_id`/`away_team_id` in `stats-mirror-936-v3/game.parquet` (`6` NBA Cup flex RS games [`4` inside the `2,450` matched RS set, `0.16%`] plus all `5` `2026` NBA Finals games `0042500401`–`0042500405`), and `6` `2024-25` Playoff games (`0042400112`, `0042400121`, `0042400223`, `0042400233`, `0042400303`, `0042400312`) have **no row at all** in `stats-mirror-936-v3/game.parquet` (`11` of `169` holdout Playoff games total, `6.5%`).
   - **Impact on H2:** Those `11` Playoff games (including the Finals Game 5 worked example below) and `4` matched RS games fell back to `rotation_2026.parquet`, which carries **no T-30 injury input**, yet are included in the reported `T-30 Primary` aggregates.
   - **Impact on H4 Totals:** `build_h4_totals_2026()` omitted the `rotation_2026` fallback, so all **17 missing games** received zero-filled player features (`pl_poss36`, etc.) — creating an extreme outlier on `0042400121` (`h4_total = 105.33` vs. `h2_total = 223.15`, actual `235.0`) — and those zero-filled rows then entered subsequent weekly refits, shifting H4 predictions by `> 0.05` points on `72/84` `2024-25` Playoff games, `1,171/1,230` `2025-26` RS games, and `84/85` `2025-26` Playoff games. Per one-shot scoring discipline, the official locked totals below (`18.2933` RS / `19.0791` Playoffs) are kept verbatim; an independent reviewer's non-locked diagnostic rerun restoring the `rotation_2026` fallback yielded `18.2793` RS and `17.4937` Playoffs.
2. **Small same-day `skeleton_2026` leak for debuting / 450-day-gap players:** `stage31_panels_and_enrich.py` unions `roster` with `logs` so debuting players receive a daily rating snapshot; for players with no NBA game in the prior 450 days, having a rating row reveals that they appeared that day. An independent reviewer sensitivity test treating all such players as unrated moved pooled `2024–26` RS RMSE by `+0.00036` on Standalone H2 (`13.61628 -> 13.61664`) and `+0.00023` on Ensemble 50/50 (`13.62189 -> 13.62212`). Must be removed before any live or prospective use.
3. **Biographical snapshot & minor DEV box discrepancies:** `player_index.parquet` height/position used for coarse `Guard`/`Wing`/`Big` grouping reflects a December 2026 snapshot (PR #994). Two early DEV games (`0021500994`, `0021601203`) differ by one point between calendar logs and box scores.

---

## One-shot locked evaluation (`2024-25` & `2025-26`, zero `2026-27` rows)

All paired 95% confidence intervals use 10,000-draw cluster bootstrap (`seed=535`), clustered by Monday calendar week for Regular Season and by series for Playoffs. Negative ΔRMSE and negative ΔLL favor the row model.

### 1. Regular Season — Pooled Evaluation (`2024-25` + `2025-26`, `n = 2,450` matched RS games & MLs)

| Model | Margin RMSE ↓ | MAE ↓ | Win LL ↓ | Brier ↓ | ΔRMSE vs Vegas Close [95% CI] | ΔRMSE vs JALEN v1 [95% CI] | ΔRMSE vs JALEN v2 [95% CI] | ATS All (2,419) | ATS ≥ 2 pts | ATS ≥ 3 pts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Vegas Close | 13.71689 | 10.67480 | 0.57578 | 0.19672 | — | +0.02543 | +0.03700 | — | — | — |
| JALEN v1 (live incumbent) | 13.69146 | 10.68681 | 0.57538 | 0.19609 | −0.02543 [−0.1161, +0.0633] | — | +0.01157 [−0.0187, +0.0420] | 52.42% | 53.87% (852) | 57.36% (394) |
| JALEN v2 (Arm 2) | 13.67989 | 10.67165 | 0.57343 | 0.19537 | −0.03700 [−0.1290, +0.0524] | −0.01157 [−0.0420, +0.0187] | — | 52.50% | 55.57% (835) | 56.93% (404) |
| **APEX Standalone H2 [T-30 Primary]** | **13.61628** | **10.60749** | 0.57274 | 0.19509 | **−0.10062 [−0.1939, −0.0096]** | **−0.07519 [−0.1454, −0.0016]** | −0.06362 [−0.1270, +0.0015] | **54.15%** | **56.79% (928)** | 57.48% (468) |
| **APEX Ensemble 50/50 [T-30 Primary]** | **13.62189** | **10.61272** | **0.57126** | **0.19452** | **−0.09500 [−0.1823, −0.0102]** | **−0.06957 [−0.1139, −0.0232]** | **−0.05800 [−0.0908, −0.0249]** | **53.70%** | **56.70% (806)** | **58.04% (367)** |
| *APEX Standalone H2 [T-0 Oracle Diag]* | *13.61027* | *10.60178* | *0.57330* | *0.19535* | *−0.10662 [−0.2017, −0.0166]* | *−0.08119 [−0.1532, −0.0069]* | *−0.06962 [−0.1354, −0.0038]* | *54.49%* | *57.57% (912)* | *57.85% (465)* |
| *APEX Ensemble 50/50 [T-0 Oracle Diag]* | *13.61858* | *10.60971* | *0.57154* | *0.19464* | *−0.09831 [−0.1855, −0.0145]* | *−0.07288 [−0.1179, −0.0267]* | *−0.06131 [−0.0949, −0.0282]* | *54.20%* | *56.98% (788)* | *58.97% (368)* |

Paired pooled `2024–26` Win Log Loss for **APEX Ensemble 50/50 [T-30 Primary]** (`0.57126`):
- vs. JALEN v2 (`0.57343`): **`−0.00217` [`−0.00380`, `−0.00049`]** (entire 95% CI below zero).
- vs. Vegas Close (`0.57578`): `−0.00452` [`−0.00986`, `+0.00073`].
- Mean signed home-margin bias: Vegas Close `+0.173`, JALEN v1 `+0.280`, JALEN v2 `+0.287`, APEX Ensemble T-30 `+0.416`, APEX Standalone H2 T-30 `+0.545`.
- **ATS uncertainty:** ATS percentages above carry wide sampling intervals (independent review places pooled all-games `53.70%` at `51.4%–56.0%` 95% CI, spanning the `52.4%` −110 break-even mark).

### 2. Regular Season — Season-by-Season Breakdown & DEV Reproduction

| Slice (`n`) | Vegas Close RMSE / LL | JALEN v1 RMSE / LL | JALEN v2 RMSE / LL | APEX Standalone H2 [T-30] RMSE / LL | APEX Ensemble 50/50 [T-30] RMSE / LL | Ens ΔRMSE vs Close [95% CI] | Ens ΔRMSE vs v1 [95% CI] | Ens ATS All / ≥2 / ≥3 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **DEV `2019–24`** (7,057) | 13.14852 / 0.60465 | 13.15216 / 0.60675 | 13.14071 / 0.60612 | 13.14493 / 0.60716 | **13.11593** / 0.60544 | −0.03260 [−0.0868, +0.0208] | **−0.03623 [−0.0616, −0.0116]** | 52.65% / 54.91% / 55.79% |
| **Eval `2024-25`** (1,225) | 13.50887 / 0.58142 | 13.52206 / 0.58127 | 13.49068 / 0.57887 | **13.37131 / 0.57512** | 13.40588 / 0.57576 | −0.10299 [−0.2241, +0.0088] | **−0.11618 [−0.1641, −0.0693]** | 54.06% / 58.40% / 61.08% |
| **Eval `2025-26`** (1,225) | 13.92181 / 0.57014 | 13.85880 / 0.56950 | 13.86652 / 0.56799 | 13.85691 / 0.57035 | **13.83453 / 0.56677** | −0.08728 [−0.2255, +0.0385] | −0.02427 [−0.0963, +0.0475] | 53.34% / 55.04% / 55.50% |

**Plain reading of season heterogeneity:** Most of the pooled `2024–26` gain came from **`2024-25`** (where Standalone H2 beat JALEN v1 by `−0.15074 [−0.2195, −0.0836]`, JALEN v2 by `−0.11937 [−0.1856, −0.0559]`, and Vegas Close by `−0.13755 [−0.2569, −0.0271]`). In **`2025-26`** alone, Standalone H2 vs. JALEN v1 was essentially a tie (`−0.00188 [−0.1202, +0.1174]`, LL `0.57035` vs. `0.56950`), and while Ensemble 50/50 posted the lowest point estimates in `2025-26` on RMSE (`13.83453`), MAE (`10.80457`), and Win Log Loss (`0.56677`), **no `2025-26` T-30 RMSE or log-loss 95% CI excluded zero**. Likewise on DEV (`2019–24`), Standalone H2 vs. Vegas Close was only `−0.00359 [−0.0605, +0.0530]`.

### 3. Playoffs — Standalone APEX H2 (Series-Cluster 95% CIs)

| Slice (`n` games / series) | Vegas Close RMSE / LL | APEX H2 [T-30 Primary*] RMSE / LL | ΔRMSE vs Close [95% CI] | ATS All / ≥ 2 pts |
|---|---:|---:|---:|---:|
| DEV `2018–24` (585 / 105) | 13.88364 / 0.63228 | 13.96111 / 0.63866 | +0.07746 [−0.1645, +0.3277] | 51.56% / 48.94% |
| DEV `2021–24` (338 / 60) | 14.53620 / 0.64754 | 14.45979 / 0.64475 | −0.07641 [−0.3594, +0.2131] | 51.94% / 48.95% |
| Eval `2024-25` (84 / 15) | 15.93927 / 0.64251 | 16.15555 / 0.65113 | +0.21629 [−0.3791, +0.8992] | 53.01% / 47.73% |
| Eval `2025-26` (85 / 15) | 15.81216 / 0.65363 | 16.21304 / 0.65971 | +0.40089 [−0.2912, +1.1611] | 49.41% / 58.33% |
| **Eval Pooled `2024–26` (169 / 30)** | **15.87546 / 0.64810** | 16.18449 / 0.65544 | +0.30903 [−0.1542, +0.8135] | 51.19% / 53.26% |

*`11` of the `169` Playoff games (`2024–26`), including all five `2026` Finals games, fell back to `rotation_2026` without T-30 injury input (see defect #1 above).

**Honest assessment:** APEX did **not** beat Vegas Close in the `2024–26` Playoffs (`+0.309` RMSE across 30 series, 95% CI spanning zero). High series-to-series variance (`~15.9` RMSE), the absence of a second ensemble arm in Playoffs, the 11 missing-minutes fallback games, and mid-series schematic/rotation adjustments captured by closing lines remain open challenges.

### 4. Game Totals (`0.75 H4 Physics + 0.25 H2 Total`)

| Slice (`n`) | Vegas Close RMSE | H2 Total RMSE | H4 Physics RMSE | APEX (75/25) RMSE | Bias | ΔRMSE vs Close [95% CI] |
|---|---:|---:|---:|---:|---:|---:|
| DEV RS `2019–24` (7,058) | 18.2277 | 18.5816 | 18.6216 | 18.5744 | +0.31 | +0.3467 [+0.245, +0.454] |
| Eval RS `2024-25` (1,230) | 17.6015 | 17.8396 | 17.8750 | 17.8353 | −0.59 | +0.2338 [+0.070, +0.416] |
| Eval RS `2025-26` (1,230) | 18.3380 | 18.8223 | 18.7582 | 18.7401 | −1.63 | +0.4021 [+0.193, +0.634] |
| **Eval RS Pooled `2024–26` (2,460)** | **17.9735** | 18.3375 | 18.3219 | 18.2933* | −1.11 | +0.3197 [+0.181, +0.468] |
| DEV PO `2018–24` (585) | 18.2069 | 19.0363 | 18.6139 | 18.5441 | +2.00 | +0.3371 [+0.018, +0.645] |
| **Eval PO Pooled `2024–26` (169)** | **17.5811** | 17.8882 | 20.3136* | 19.0791* | −1.26 | +1.4980 [−0.426, +4.558] |

*Official locked figures retained verbatim. As detailed in defect #1 above, `build_h4_totals_2026()` zero-filled player features for all **17** holdout games missing from `minutes_v2_2026` (11 PO + 6 RS), contaminating later weekly refits across `72/84` `2024-25` PO games, `1,171/1,230` `2025-26` RS games, and `84/85` `2025-26` PO games (non-locked diagnostic with fallback restored: `18.2793` RS, `17.4937` PO). RS Totals still trail Vegas Close by `~0.30–0.32` RMSE regardless.

---

## Exact Attribution Closure & 1946–2026 Historical Impact

### Exact game-level attribution ledger (`ledger_h2_t30_2026.parquet`)
Across all `14,128` games (`2016`–`2026`, `405,076` rows) and specifically across all `2,629` holdout RS+PO games (`2024–26`):
- **Max margin closure error:** `1.24e-14` overall (`1.07e-14` on `2024–26`).
- **Max total closure error:** `1.42e-13` overall (`1.14e-13` on `2024–26`).
- **Worked example — 2026 Finals Game 5 (`0042500405`, `2026-06-13`, SAS vs. NYK; note: one of the 11 Playoff games using `rotation_2026` fallback without T-30 injury input):** `h2_margin = +8.6577`, closing as `Context (+5.6711) + Players (+2.9866) = +8.6577` (`|diff| = 1.78e-15`), led by Victor Wembanyama (`+8.02` pts: `+9.21` Four Factors, `−0.11` matchups on `40.0` projected min), Karl-Anthony Towns (`−3.45`), OG Anunoby (`−2.59`), Jalen Brunson (`−1.86`), Julian Champagnie (`+1.83`), Josh Hart (`−1.75`), Dylan Harper (`+1.68`), and De'Aaron Fox (`+1.47`).

### 80-season historical player impact (`historical_1946_2026.parquet`, `37,476` player-seasons)
Unifies Era-1 box-only ridge/Kalman ratings (`1946-47`–`1995-96`, 1980s box-mask validation `centered_r2 = 0.7339`, `99.7%` within 95% CI; `35,143` pre-PBP games walk-forward `11.5254` RMSE) with all 30 Gold FT-aware PBP APEX seasons (`1996-97`–`2025-26`). Selected RS leaders (`1,000+` min, O + D = Net per 100 poss, exact Four-Factor sum):
- **1961–62 (`1951_partial`):** Wilt Chamberlain `+8.59` (`O +5.05 / D +3.54`), Oscar Robertson `+6.18`, Walt Bellamy `+5.93`, Elgin Baylor `+5.85`, Bill Russell `+4.35` (`#1 D +3.86`).
- **1985–86 (`1979_four`):** Larry Bird `+5.77`, Magic Johnson `+5.11`, Hakeem Olajuwon `+4.71`, Isiah Thomas `+4.25`, Charles Barkley `+3.81`, Kareem Abdul-Jabbar `+3.52`.
- **1995–96 (`1979_four`):** David Robinson `+6.82`, Michael Jordan `+6.33`, Shaquille O'Neal `+6.13`, Hakeem Olajuwon `+5.15`, Karl Malone `+4.87`, John Stockton `+4.70`, Scottie Pippen `+4.66`.
- **2002–03 (`pbp_gold_apex`):** Shaquille O'Neal `+5.65`, Tim Duncan `+4.94`, Kevin Garnett `+4.21`.
- **2015–16 (`pbp_gold_apex`):** Stephen Curry `+12.03` (`O +12.58`, `O shot +9.48`), Draymond Green `+11.51` (`D +7.68`), Chris Paul `+11.40`, Russell Westbrook `+10.68`, LeBron James `+10.61`.
- **2024–25 (`pbp_gold_apex`):** Nikola Jokić `+14.37` (`O +10.46 / D +3.92`), Giannis Antetokounmpo `+10.79`, Shai Gilgeous-Alexander `+10.77`, Victor Wembanyama `+10.22` (`D +7.98`).
- **2025–26 (`pbp_gold_apex`):** Victor Wembanyama `+15.61` (`O +5.63 / D +9.99`, `D shot +7.40`), Nikola Jokić `+14.55` (`O +10.03 / D +4.51`), Shai Gilgeous-Alexander `+10.77`, Chet Holmgren `+9.56`, Giannis Antetokounmpo `+9.32`.

---

## Reproducibility & Artifact Digests

- **Tracked core library & unit tests (frozen at `a6063061`):** `src/bil/models/apex/{__init__,config,ratings,head,history}.py`, `tests/test_apex.py` (H2 future-truncation invariance `atol=0.0`, exact `< 1e-12` ledger closure, offseason clock regression guard, `MAX_SEASON_END` config/history guard, zero market-line lineage via `tests/test_market_eval_lineage.py`). Open follow-up test gaps: direct unit tests for `PriorStage`, `fast_block`, `extract_snapshot`, strict H4 causality, and enforcing `MAX_SEASON_END` inside `head.py`/`ratings.py`.
- **Local Phase 3 pipeline scripts** (external SSD, `/Volumes/Mini SSD/bil-nextgen-out/phase3/`, untracked) & SHA-256 digests:
  - `stage31_panels_and_enrich.py`: `376ec539c4417b446bf7621df5638d3a634378a3c424dd8f30cf3e88d4bae39f`
  - `stage31_minutes_v2_2026.py`: `311c6f93d8ed25045dc6dfb908fbe2b48faf66f6c99bda3f3165ea222e046364`
  - `stage32_apex_daily_2026.py`: `a9ba70f903c804e1595cf22cd768b694e976be685cd38462379cc99e44630d8a`
  - `stage33_apex_forecasts_and_history_2026.py`: `106a256d666a753a7dd887232d35500742d1dd391b401449e1c2706cab733cb1`
  - `stage34_locked_holdout_eval.py`: `5ec34de279f81dd4f97f3eab054274ecd092ccfda084d402d54482bd82626295`
- **SHA-256 digests of evaluated Phase 3 artifacts:**
  - `apex_forecasts_2026.parquet`: `6eb876e176dd88af5b0b5563be6a76d221191a692ac893ab33d3b6b18e30f2c6`
  - `ratings_apex_daily_2026.parquet`: `ddec9a163515739c97765fe7ea03ae085d7150a25d91871a1a4267272ddd8215`
  - `minutes_v2_2026.parquet`: `6506ba91f8071333aa4d011ed9255f1119a0f9ffb3602ff95a410058ea4d37ea`
  - `ledger_h2_t30_2026.parquet`: `e6f6f6e2ef008e3e17f43b868f776ef9de9bd4af01d90225288984dfc2deb9bc`
  - `historical_1946_2026.parquet`: `3d6bbb0445784e2c898c08ede8c39eeba9dc052ad0e1d22dfa59f15783955402`

## Next steps (not authorized here)

1. Fix `minutes_v2` game-schedule ingestion (sourcing games/team IDs from canonical box/game logs rather than relying solely on `stats-mirror-936-v3/game.parquet`, which omits 6 `2024-25` Playoff games and leaves null team IDs on 6 NBA Cup + 5 `2026` Finals games), restore the `rotation_2026` fallback in `H4` Totals (and pre-register H4's online recursion constants cleanly), remove the debut/450-day-gap `logs` union from `skeleton_2026`, and add `MAX_SEASON_END` enforcement + unit tests inside `head.py`/`ratings.py`.
2. Any prospective `2026-27` or live evaluation requires separate maintainer authorization, a tracked end-to-end runner wired to live T-30/tipoff feeds, and a fresh pre-registration freeze evaluated strictly on **future games played after that freeze** (not `2026-27` games through December 23, whose published repo findings informed upstream design choices).
