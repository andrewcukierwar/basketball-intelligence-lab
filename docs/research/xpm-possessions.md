# xPM luck-adjusted possession targets and game-state controls (M11a.2, #352)

**Status:** Built, and the #352 falsification check **fails on the drift criterion** (below). Implements specification [§3.1, §3.2](xpm-methodology.md), the control construction of §3.3 (the RAPM fit is #353), §3.9 and §4, under [ADR-0056](../DECISIONS.md#adr-0056--xpm-architectural-reference-and-use-of-published-xpm-values). Aggregates: [xpm-possessions-v1.json](xpm-possessions-v1.json). Code: `src/bil/models/xpm/possessions.py`. Tests: `tests/test_xpm_possessions.py`.

**Labels:** Documented, Inferred, Experimental, Original, as in the specification. No xPM, EPM or game-line value is read anywhere.

## Build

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

## Falsification (pre-2023 development seasons only)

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
