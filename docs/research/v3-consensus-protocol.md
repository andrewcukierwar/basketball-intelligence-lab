# M12 v3 Consensus + Availability-Disruption + Spatial Shot-Quality Protocol (#740)

**Original · 2026-12-19 · [#740](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/740) (Parent [#723](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/723)) · written before Gold/Silver scoring**

Read [M12 targets and readiness](sub13-readiness.md) and the [#729 historical comparison](sub13-results.md) first. This is a retrospective research experiment with development-exposed parents (2021–22 and 2022–23 development; 2023–25 Gold and 2025–26 Silver previously inspected in M11/#686/#729). Nothing here modifies #44, #170, #544, #680, or any live job.

## Objective and controls

Predict final home minus away points including overtime at T−30 on every oriented regular-season game in the #686 extended universe (exact #536 keys, dates, labels, and counts: 1,230 / 1,225 / 1,225 across 2023–25). Warm-start in 2012–20; screen and select strictly on 2021–22 and 2022–23 (1,230 games each). Score Gold (2023–24, 2024–25 pooled) and Silver (2025–26) once from a clean, Opus-reviewed commit after locking the development decision.

Controls on identical stress keys:
1. **Original Ten** (`ten`): frozen #536 ten-arm ensemble on `pure39` minutes.
2. **Ten + Return** (`ten_return`): frozen #536 ten-arm ensemble on #727 `Return` minutes (primary research benchmark per #723).
3. **Ten + Return-EB** (`matched`): frozen #536 ten-arm ensemble on the exact challenger `Return-EB` minutes (matched-minutes control).
4. **Rotation + Return** (`rotation`): frozen #728/#729 challenger baseline.

## Model specification (frozen constants before scoring)

1. **Walk-forward Empirical Bayes availability (`Return-EB`)**:
   - Start from the exact #726 T−30 `#669 full-v6` reports and #727 `Return` workloads (preserving every fallback, unresolved-player handling, and 48-minute water-filling cap).
   - Maintain per-status Beta-Binomial play-probability estimates for `doubtful`, `questionable`, and `probable`, initialized at 50 pseudo-observations centered on the #170 weights (`0.25`, `0.50`, `0.85`). Keep `out = 0.0` and `available = 1.0`.
   - Update counts strictly from matured past games (`known_ord < game_day.toordinal()`) using official box participation (`MIN > 0`). Rescale listed players in `Return` by `p_eb(status) / WEIGHTS[status]` and re-allocate via `allocate()` to 240 minutes (falling back to `Return` if fewer than 5 players remain).

2. **Scale-matched Multi-Rating Consensus**:
   - Preserve `#684 final-r1` `netdiff_slots` on 2012–20 warm history (`pure39`).
   - From 2021 onward, substitute `Return-EB` minutes into `#684` and compute each M11 rating adapter's slot-sum net differential (`sum(m_i / 48 * total_impact_i)` using each adapter's `team().cold` prior — i.e. `game_cold` when set, else `sum(cold)` — matching `#536`) on `Return-EB` minutes.
   - At each Monday-week checkpoint (`known_ord < cutoff`), compute each arm's Bayesian-shrunk margin slope (`prior_n = 120`, `prior_sd = 6.0`, `prior_slope = 1.0`) and `#684`'s margin slope (`prior_n = 200`, `prior_sd = 7.5`, `prior_slope = 0.80`) strictly from matured `>= 2021` games (failing closed if any slope is `<= 1e-6`), then map each arm into `#684` slot units via `ratio = sl_arm / sl_684`.
   - Two predeclared candidate families screened on development only:
     - **`core6_eb_lc`**: equal average of the six modern daily possession/box/RAPM systems (`epm_v2`, `xpm`, `darko_dpm`, `openrapm`, `ei_daily`, `current_pulse`), blended `85% / 15%` with `Return-EB` `#684`.
     - **`all10_prec_eb_lc`**: all ten M11 arms weighted by expanding strictly-earlier training-window precision `softmax(-0.25 * (train_MSE_k - min_MSE))` over centered slope fits on matured games `< cutoff` (equal weights below 100 matured games), blended `85% / 15%` with `Return-EB` `#684`.

3. **Era-Decoupled Unified Context + Pace + Absence-Disruption Head**:
   - Weekly Monday checkpoints (`known_ord < cutoff`, `season <= eval_season`, ≥30 matured games else `0.99 * nd + 2.0 * home_ind` fallback).
   - Design columns (14 total, unpenalized intercept `1e-6`):
     - `#686` B core (10 columns, same predeclared penalties `10` on `nd`, `home_ind`, `nd_x_pace`, and `100` on `rest_diff_cap3`, `b2b_home`, `b2b_away`, `travel_away_log1p_km`, `tz_shift_away`, `altitude_flag`, `pace_dev`).
     - `nd_avail_era = nd * 1[season >= 2021]` (penalty `500`), decoupling noisy 2012–20 `pure39` attenuation from 2021+ availability-aware multi-rating consensus.
     - `lost_30 = (away.lost - home.lost) / 30` and `largest_30 = (away.largest - home.largest) / 30` when `season >= 2021`, else `0` (penalty `196` each), capturing proportional-redistribution bias and rotation disruption.

4. **Stage-2 Lineup-Controlled Spatial Shot-Quality Daily Team SRS (`LC xORTG`)**:
   - Using SHA-256-pinned `shotdetail_YYYY.tar.xz` (`2011..last`), fit hierarchical empirical-Bayes expected FG% by `(SHOT_ZONE_BASIC, SHOT_ZONE_RANGE, action_bucket)` strictly from completed prior seasons (`< Y`, seasonal decay `0.80`). Zero same-season lookahead.
   - Combine per-game spatial `xPTS_fg + 0.775 * FTA` per `poss` (SHA-256-pinned `team_game_logs.parquet`, regular-season IDs `20_000_000 <= gid < 30_000_000`) to obtain `xORTG` per team-game, and subtract the leverage-weighted on-court 5-man lineup differential `0.5 * (sum(off5 #684 net) - sum(def5 #684 net))` (strictly pregame `#684` ratings mapped onto SHA-256-verified `panel-cache-v2` regular-season possessions, zero for unrated players).
   - At each game day (`known_ord < day`), solve a daily opponent-adjusted O/D Ridge SRS (`half_life = 35d`, `ridge = 14.0`, HCA ridge `1.0`, ≥10 in-season games else prior carry, offseason carryover `0.35` re-solved with `max(half_life, 90d)` when ≥50 prior-season games exist) strictly on matured games.
   - Apply `(home_off + home_def) - (away_off + away_def)` as a 1-parameter Stage-2 weekly ridge residual (`penalty = 250.0`, `season >= 2013`, `known_ord < cutoff`, ≥50 games; require exact game-ID key equality with the pool).

5. **Win Probabilities**:
   - Earlier-season OOF Platt calibration (`#686`/`#728` exact procedure: `years < season & known_ord < cutoff`, ≥200 games else `FALLBACK_SIGMA = 13.5`).

## Selection and evaluation rules

- **Development selection (2021–22 & 2022–23)**: select the lowest pooled development RMSE candidate among `{core6_eb_lc, all10_prec_eb_lc}` that beats `Rotation + Return` in both development seasons with pooled weekly 95% upper bound below zero, pooled log loss degradation ≤0.001, `|pooled margin bias| ≤ 1.0`, and `|pooled win bias| ≤ 0.02`. Save the frozen development decision and its SHA-256 before running stress.
- **Stress evaluation (Gold pooled & Silver)**: require exact development parity (`1e-9`) after extending history to 2025, exact #536 ten-arm replay parity, and evaluate all #723/#729 hurdles jointly against `Original Ten`, `Ten + Return`, and `Ten + Return-EB` (point gain ≥ max(0.05, 1% of control RMSE), upper 95% Monday-week CI < 0 across 10,000 draws seed 535, log loss harm ≤0.001, `|margin bias| ≤ 1.0`, `|win bias| ≤ 0.02`, both-team report support ≥95%). Report absolute RMSE and MSE − 169 separately.
- **Isolated closing-spread diagnostic**: run ONLY after `decision.json` and `predictions.json` are written and hashed, verifying the #671 `lines.parquet` SHA-256 on common game IDs. Closing spreads never inform training, calibration, tuning, or selection.
