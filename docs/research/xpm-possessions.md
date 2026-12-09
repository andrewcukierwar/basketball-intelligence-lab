# xPM luck-adjusted possession targets and game-state controls (M11a.2, #352)

**Status:** v3 (#427, trailing-window recentering) supersedes v2, which superseded v1. See [v3](#v3-trailing-window-recentering-427). v1 failed the #352 drift criterion (below). v2 adds an as-of league recentering of p̂ (Original amendment, [§3.2](xpm-methodology.md)) and reduces the drift but **still exceeds 0.2 per 100 in some seasons** (see [v2](#v2-as-of-league-recentering-supersedes-v1)). Implements specification [§3.1, §3.2](xpm-methodology.md), the control construction of §3.3 (the RAPM fit is #353), §3.9 and §4, under [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values). Aggregates: [v1](xpm-possessions-v1.json), [v2](xpm-possessions-v2.json), [v3](xpm-possessions-v3.json). Code: `src/bil/models/xpm/possessions.py`. Tests: `tests/test_xpm_possessions.py`.

**Labels:** Documented, Inferred, Experimental, Original, as in the specification. No xPM, EPM or game-line value is read anywhere.

## Build (v1 history; v2 below supersedes it and adds the recentering)

`python -m bil.models.xpm.possessions <data_root> <out> [--falsify-json PATH]`

- One Parquet per season under `data/processed/xpm-possessions-v1/` (private, gitignored), plus `manifest.json` with input SHA-256s (198 files), code hashes (this module, `lebron.luck`, `rapm.context_ablation`, `rapm.final_context_masks`), the git commit, configuration, runtime and peak RSS.
- 19 canonical seasons (start years 2004 to 2025), **4,038,031** rows. Start years 2003, 2011, 2013 and 2017 have no canonical rows and are absent, as the specification says.
- Runtime 355 s (single process). Peak RSS 0.92 GB (limit 12 GB).
- Columns per row: keys; `model_points`; attempt counts and makes by class; `d_ft`, `d_fg3`, `d_fg2` (Σ p̂ − made); `y_raw`, `y_w0`, `y_w25`, `y_w50` (points per possession, not per 100); the #24 and #223 control columns (`offense_home`, `margin_clipped`, `margin_clipped_x_late`, `period_2/3/4`, `overtime`, `end_of_period`, `final_two_minutes`); `margin`, `remaining_s`, `garbage`, `foul_state`, `foul_state_wide`, `gt_weight`; `home_before`, `away_before`.
- Target parity: `y_w0` equals `adj_shooter_modelrow_asof` of `lebron-luck-v4` (#314/#392) to 1e-15 on every development season, so the FT and 3PA terms reproduce the frozen #314 extraction exactly.

## Decisions on points the specification leaves open (all Original)

1. **fg2 ownership.** #314's `OWNED_SQL` is reused by import with its class filter widened from `('fg3','ft')` to `('fg2','fg3','ft')`. The text is checked at import time. Makes belong to the possession `score_allocation` credits, misses to the unique same-team possession containing the event. Owned makes equal allocated makes in every season (asserted).
2. **fg2 p̂.** X_2P = 127.33. Prior-season fg2 is (fgm − fg3m, fga − fg3a) from the pinned player box logs, padded toward the prior-season league fg2 rate from the pinned team logs. The current-season count is the shooter's earlier model-row fg2 attempts.
3. **As-of clock.** A possession on date *d* sees only attempts dated strictly before *d* (the `ASOF ... game_date >` join of #314). Same-day games and earlier events in the same game are never used, so there is no within-game look-ahead.
4. **One target per possession.** The shooter's p̂ adjusts the shooter's offense row. The opposing defense uses the same row, so there is no team-opponent rate.
5. **Game state.** #24's `CONTEXT_SQL` (score and clock at the last event sequenced strictly before the possession's first event), elapsed time clamped to the period start as `multiseason` does, and #24's `feature_columns` unchanged. Neutral-site possessions code `offense_home` as 0. A possession with no earlier event has score 0–0 and the period-start clock.
6. **`foul_state`** (period ≥ 4, ≤ 60 s left inclusive, offense leads by 1 to 10 inclusive, unclipped margin). `foul_state_wide` is ≤ 120 s and 1 to 12. `gt_weight` is 0.5 on garbage rows and 1 otherwise (#24's `W_half`). The primary uses the `garbage` column. The arms choose columns in #353.
7. **Garbage time** is restated as period ≥ 4 and |home_before − away_before| ≥ 20. A parity test compares it with `final_context_masks.garbage_time` on synthetic edges and on the real 2021–22 `SeasonLoad`.
8. **Playoff and play-in rows** stay in the build (the specification trains on regular season and playoffs). The falsification reports `all` and `regular` scopes.
9. **Residual variance** is operationalized as the variance of the target after removing additive offense-team and defense-team season means (30 alternating passes), per season. Split-half (even and odd game-id) correlation of team offense and defense means is reported alongside.

## v1 falsification (pre-2023 development seasons only; superseded by v2)

Computed only on 16 seasons with start years ≤ 2022 (all end before 2023-07-01). Seasons from 2023–24 were built but never read by the check. Regular-season scope. Drift is the league mean of adjusted minus actual points per 100.

| Season | Possessions | Actual pts/100 | Drift w0 | Drift w25 | Drift w50 | Resid. var. ratio w0 | w25 | w50 | Split-half offense r, raw | w25 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2004–05 | 190,976 | 100.91 | −0.935 | −1.235 | −1.535 | 0.727 | 0.509 | 0.365 | 0.74 | 0.86 |
| 2005–06 | 192,218 | 101.33 | −0.411 | −0.615 | −0.818 | 0.720 | 0.507 | 0.365 | 0.70 | 0.78 |
| 2006–07 | 193,042 | 101.44 | −0.502 | −0.646 | −0.791 | 0.713 | 0.505 | 0.366 | 0.65 | 0.77 |
| 2007–08 | 196,672 | 103.06 | −0.715 | −0.813 | −0.911 | 0.696 | 0.491 | 0.354 | 0.74 | 0.83 |
| 2008–09 | 196,673 | 103.55 | −0.782 | −0.885 | −0.988 | 0.697 | 0.493 | 0.357 | 0.64 | 0.80 |
| 2009–10 | 198,545 | 103.35 | +0.130 | −0.041 | −0.211 | 0.703 | 0.497 | 0.361 | 0.72 | 0.70 |
| 2010–11 | 195,773 | 102.89 | −0.619 | −0.622 | −0.625 | 0.698 | 0.492 | 0.356 | 0.70 | 0.70 |
| 2012–13 | 193,600 | 102.03 | −0.892 | −1.093 | −1.294 | 0.675 | 0.477 | 0.345 | 0.73 | 0.76 |
| 2014–15 | 198,834 | 102.02 | +0.126 | +0.117 | +0.107 | 0.652 | 0.463 | 0.339 | 0.86 | 0.87 |
| 2015–16 | 201,472 | 102.62 | −0.717 | −0.951 | −1.185 | 0.627 | 0.445 | 0.324 | 0.73 | 0.87 |
| 2016–17 | 203,037 | 105.24 | −0.652 | −0.915 | −1.177 | 0.598 | 0.428 | 0.316 | 0.62 | 0.85 |
| 2018–19 | 210,210 | 107.30 | +0.083 | −0.075 | −0.232 | 0.558 | 0.406 | 0.306 | 0.69 | 0.86 |
| 2019–20 | 181,335 | 107.35 | −0.637 | −0.826 | −1.014 | 0.535 | 0.393 | 0.299 | 0.55 | 0.64 |
| 2020–21 | 186,134 | 109.31 | −0.825 | −0.957 | −1.088 | 0.525 | 0.386 | 0.294 | 0.72 | 0.83 |
| 2021–22 | 208,789 | 108.85 | +0.571 | +0.398 | +0.225 | 0.529 | 0.391 | 0.301 | 0.77 | 0.88 |
| 2022–23 | 209,942 | 111.27 | −0.942 | −1.222 | −1.503 | 0.540 | 0.401 | 0.310 | 0.57 | 0.66 |

- **Variance: passes.** The luck adjustment cuts the team-effect residual variance in every season and every scope (0.52 to 0.73 of raw at w0, 0.39 to 0.51 at w25, 0.29 to 0.37 at w50). Team offense split-half reliability rises with w₂ in most seasons. No season fails to reduce variance.
- **Drift: fails.** Of 16 regular-season seasons, 13 exceed 0.2 per 100 at w0 and at w25, and 15 at w50. The mean signed drift is −0.48 (w0), −0.65 (w25) and −0.82 (w50) per 100. Mean absolute drift is 0.58, 0.68 and 0.80. Across scopes, `drift_flags` lists 83 season, scope and arm cells.
- **Diagnosis (partly Inferred).**
  - The FT and 3PA terms (w0) already exceed 0.2 and match #314's frozen `shooter_modelrow_asof` exactly, so the drift is not caused by the new 2PA code or fg2 ownership. #314's own level shift is the same number.
  - The drift is mostly the 3PA term (a mean p̂ about 0.5 to 1.5 points of make rate below the realized rate in most seasons). The 2PA term adds about −0.04 to −0.27 per 100 per 0.25 of weight, because mean p̂ is about 0.1 to 1.0 points of make rate low in most seasons.
  - By season third, the shortfall is largest in the first two thirds and often vanishes or reverses in the last third, which points to the prior (prior-season box-log rate, padded) sitting below the current in-season model-row make rate while the as-of counts are still thin (`drift_decomposition` in the JSON). Candidate causes (Inferred, untested): the box-log prior counts attempts the model rows drop, and league shooting rates rise across seasons. This is a diagnostic, not a fix. The specification pins the p̂ rule, so nothing was retuned.
- **Consequence.** Under #352's falsification clause, the 2PA padding and prior logic must be diagnosed before #354 relies on these targets. A constant level shift is absorbed by the RAPM intercept (the controls are unpenalized and the model has an intercept), but the drift varies by season and by team-shooter mix, so the maintainer should decide whether the deviation is acceptable or the prior needs an Original rule (for example a league-level as-of recentering) before #353 and #354.

## v2: as-of league recentering (supersedes v1)

**Why.** v1's drift (mean signed −0.48, −0.65 and −0.82 per 100 at w0, w25 and w50) was inherited from #314's padded p̂, which sits below the realized make rate while attempt counts are thin. The lead amended the specification (Original, 2026-12-07, before any #355 freeze, no 2023+ outcome inspected) to recenter p̂ by shot class:

- δ_c(d) = league realized make rate − league mean p̂ over regular-season, same-season, model-row owned attempts dated strictly before *d*. p̂′ = clip(p̂ + δ_c(d), 0.001, 0.999).
- δ = 0 below 500 prior league attempts of the class (Original; not tuned), which includes opening day.
- p̂′ drives every arm. The unrecentered p̂ is kept in the output as `d0_ft`, `d0_fg3`, `d0_fg2` (Σ p̂ − made) for audit only. #314 and LEBRON are unchanged.
- Build `data/processed/xpm-possessions-v2/` (new directory; v1 is kept). 4,038,031 rows, 358 s, peak RSS 1.06 GB. With the threshold set above any count, 2018–19 `y_w0` again equals #314 `adj_shooter_modelrow_asof` to 9e-16. No constant was tuned.

**Falsification, v2** (16 start years 2004 to 2022 only, regular season; drift per 100, residual-variance ratio to raw, split-half offense correlation):

| Season | Drift w0 | Drift w25 | Drift w50 | Var. ratio w0 | w25 | w50 | Split-half r raw | w25 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2004–05 | -0.175 | -0.197 | -0.220 | 0.730 | 0.514 | 0.371 | 0.74 | 0.86 |
| 2005–06 | -0.142 | -0.239 | -0.336 | 0.720 | 0.508 | 0.366 | 0.70 | 0.79 |
| 2006–07 | -0.348 | -0.325 | -0.303 | 0.714 | 0.507 | 0.369 | 0.65 | 0.77 |
| 2007–08 | -0.145 | -0.314 | -0.482 | 0.699 | 0.493 | 0.356 | 0.74 | 0.83 |
| 2008–09 | -0.193 | -0.309 | -0.424 | 0.700 | 0.496 | 0.360 | 0.64 | 0.80 |
| 2009–10 | -0.118 | -0.161 | -0.204 | 0.701 | 0.496 | 0.360 | 0.72 | 0.70 |
| 2010–11 | +0.123 | +0.014 | -0.094 | 0.701 | 0.495 | 0.359 | 0.70 | 0.71 |
| 2012–13 | +0.131 | -0.005 | -0.142 | 0.679 | 0.482 | 0.350 | 0.73 | 0.78 |
| 2014–15 | +0.063 | +0.137 | +0.210 | 0.651 | 0.463 | 0.339 | 0.86 | 0.87 |
| 2015–16 | -0.172 | -0.290 | -0.408 | 0.630 | 0.448 | 0.327 | 0.73 | 0.87 |
| 2016–17 | -0.028 | -0.097 | -0.165 | 0.600 | 0.432 | 0.320 | 0.62 | 0.84 |
| 2018–19 | -0.021 | -0.023 | -0.025 | 0.558 | 0.406 | 0.306 | 0.69 | 0.86 |
| 2019–20 | -0.107 | -0.259 | -0.412 | 0.537 | 0.395 | 0.301 | 0.55 | 0.65 |
| 2020–21 | +0.206 | +0.172 | +0.137 | 0.528 | 0.389 | 0.298 | 0.72 | 0.83 |
| 2021–22 | -0.682 | -0.878 | -1.074 | 0.525 | 0.387 | 0.296 | 0.77 | 0.88 |
| 2022–23 | -0.137 | -0.208 | -0.279 | 0.542 | 0.405 | 0.314 | 0.57 | 0.66 |

- **Drift: improved, not passed.** Seasons beyond ±0.2: 3 of 16 at w0, 8 at w25 and 11 at w50 (v1: 13, 13, 15). Mean signed drift −0.11, −0.19, −0.26 (v1: −0.48, −0.65, −0.82). Mean absolute drift 0.17, 0.23, 0.31. The largest is 2021–22 (−0.68, −0.88, −1.07). 37 season, scope and arm cells are flagged across scopes.
- **Residual decomposition** (`drift_decomposition` in the JSON, full weight, per 100). In 2021–22, fg3 is −0.58 and fg2 is −0.59. The 2PA term is the larger driver in most remaining failures (for example 2007–08 −0.40, 2019–20 −0.51 at full weight), and it scales with w₂, so the w25 and w50 arms exceed 0.2 more often than w0. Likely (Inferred, untested): the recentering cannot fix the first weeks (δ = 0 below 500 league attempts, and 2PA attempts reach that count within days, but the shooter-level padding is still thin), and same-season league rates that move late are not seen as of *d*. These are reported, not tuned, per the lead's instruction.
- **Variance: unchanged and passing.** The ratio to raw is 0.53 to 0.73 at w0, 0.39 to 0.51 at w25 and 0.30 to 0.37 at w50, and no arm fails to reduce it in any season or scope. Team offense split-half reliability still rises with w₂ in most seasons.
- **Status for #354.** The drift criterion remains unmet in some seasons and arms. The decision to proceed, or to add another Original rule, belongs to the maintainer.

## Decision (lead, 2026-12-07)

- The #352 drift criterion (|drift| ≤ 0.2 per 100) is still exceeded in some seasons after the as-of recentering, mainly through the 2PA term and in 2021-22. The falsification is recorded as triggered and diagnosed, not fixed.
- Per the specification's exit gate, no further p̂ rules or constants are added. v2 is accepted.
- The residual drift is not uniform within a season. An independent review found 2021-22 regular-season drift at w25 of Oct +1.40, Nov −0.44, Dec −1.21, Jan −0.20, Feb −1.15, Mar −1.80 and Apr −2.62 per 100 (season mean about −0.9). #353's RAPM therefore includes one unpenalized intercept per season and calendar month (specification §3.3). That absorbs month-level drift. Within-month drift is not absorbed and could load onto players whose minutes cluster in time.
- The `w2-0` arm, which has the lowest drift, is already a preregistered #355 ablation. It tests whether 2PA luck helps despite the drift, and whether the monthly intercept is enough.

## v3: trailing-window recentering (#427)

**Why.** v2 added δ(d), the season-to-date league residual of made minus p̂_raw, to p̂_raw. But p̂_raw already moves toward each shooter's own makes. Under a constant league shift *s*, an attempt's residual is *s* times its prior weight x/(a_b + x). That weight falls as the shooter accumulates attempts, so the cumulative mean overstates the current gap, and an early-season anomaly is carried into spring. In 2021-22, w25 drift ran from +1.40 in October to −2.62 in April. Synthetic tests (`tests/test_xpm_possessions.py`) show the overshoot under a constant shift and an early slump. The two new rules do not overshoot.

**Rules compared** (declared, with the selection criterion, before either build; `--recenter`):

- `trailing`, the primary: the same gap over the attempts in the 30 days ending at the last game date before *d*.
- `prior`, the sensitivity: δ is estimated against each attempt's prior-season mean and added with weight x/(a_b + x).
- `cumulative`: v2's rule, kept for reproducibility.

**Selection criterion:** fewer development seasons beyond ±0.2 per 100 at w25; ties broken by mean |monthly drift|.

**Builds** (private), at commit `b560266`: `xpm-possessions-v3` (trailing; 4,038,031 rows, 444 s, 0.96 GB) and `xpm-possessions-v3-prior` (the sensitivity). Aggregates are in [v3](xpm-possessions-v3.json) and [v3-prior](xpm-possessions-v3-prior.json). v2 was re-falsified with the same code, which adds the monthly profile ([v2 re-falsification](xpm-possessions-v2-refalsify.json). Its `contract` field is the code's, `issue-427-v3`; the build it scores is v2). Only start years 2004 to 2022 are used, regular season.

| Rule | Seasons beyond ±0.2 (w0 / w25 / w50) | Mean signed drift w25 | Mean \|monthly drift\| w25 | 2021-22 w25 | Residual-variance ratio w25 |
| --- | --- | --- | --- | --- | --- |
| v2 cumulative | 3 / 8 / 11 | −0.186 | 0.463 | −0.878 | 0.4572 |
| **v3 trailing** | **1 / 2 / 2** | **−0.088** | **0.374** | **−0.293** | 0.4578 |
| prior-weighted | 6 / 11 / 12 | −0.200 | 0.461 | −0.609 | 0.4572 |

**2021-22 monthly drift at w25** (per 100):

| Rule | Oct | Nov | Dec | Jan | Feb | Mar | Apr |
| --- | --- | --- | --- | --- | --- | --- | --- |
| v2 cumulative | +1.40 | −0.44 | −1.21 | −0.20 | −1.15 | −1.80 | −2.62 |
| v3 trailing | +1.40 | −0.45 | −0.48 | −0.02 | −0.62 | −0.51 | −0.83 |

**Result: improved, but the falsification still triggers.** `trailing` is selected under the declared rule. At w25 it still exceeds 0.2 in 2019-20 (−0.205, the bubble season) and 2021-22 (−0.29), and at w0 in 2021-22 (−0.23). Residual-variance reduction and split-half reliability are unchanged (ratio 0.4578 against 0.4572; offense split-half 0.792 against 0.794). After a gap in game dates (the All-Star break, or the 2020 hiatus before the bubble), the window ends at the last game date, so the July 2020 restart uses March's window. October is unchanged because δ is 0 or near 0 in the first days. The early-season gap comes from the prior-season padding, which no as-of league rule can see before games are played. The prior-weighted rule is worse than v2, because it does not correct the lag in each shooter's own season average. No constant was tuned, and no 2023+ outcome was read for this change. It does, however, come after `xpm-freeze-v1` was scored on 2023+ outcomes ([ADR-0061](../DECISIONS.md#adr-0061--xpm-v2-amendments-after-v1-scoring-425-426-427)). #428 builds `xpm-rapm-v3` and the downstream layers on `xpm-possessions-v3`. The `#314` `lebron.luck` code is unchanged.
