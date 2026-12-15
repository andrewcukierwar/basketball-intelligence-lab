# M12 v2 solver (#683): weighted context ridge, decay weights, diagonal Kalman

Parent #666, core spec section 3 (lead-frozen). Additive new module
`src/bil/models/m12_v2_solver.py`; no existing file under `src/` modified.
Scouts: S07 (decay/Kalman survey, read fully) and S06 section "Recommended
design" (context columns). Labels below: **Documented** = frozen spec or code
seen in the repo; **Experimental** = measured here (command/output cited);
**Original** = this module's documented convention where the spec left a choice.

## API

| Entry point | Contract |
| --- | --- |
| `fit_context_ridge(X, y, *, weights=None, Z=None, ridge_off=4000., ridge_def=8000., active=None) -> RidgeFit` | Minimises `sum w(y - a - Z.gamma - Xb)^2 + ridge_off*||b_off||^2 + ridge_def*||b_def||^2`, `a`/`gamma` unpenalised. `X` is the `build_fractional_design` CSR `(n, 1+2P)` (column 0 must be all ones, validated then ignored). |
| `RidgeFit(intercept, gamma, eff_off, eff_def, exposure_off, exposure_def, diag_off, diag_def, sigma2, n_eff)` | Raw minimiser effects (see centering below); weighted summaries consistent with `w`. |
| `predict_ridge(fit, X, Z=None)` | `intercept + Z.gamma + X_player.effects`. |
| `v1_centered(fit)` | Applies v1's centering convention (below). |
| `decay_weights(known_ord, checkpoint_ord, half_life_days)` | `0.5**(age/h)`, `age = checkpoint - known >= 1` hard error if `< 1`; `None -> 1`; no renormalisation. |
| `KalmanDiag(params)` / `KalmanDiag.from_ridge(sigma2, ridge_off, ridge_def, q_mult, q_season_mult)` | Fractional diagonal Kalman filter (below); explicit-parameter constructor also accepted. |
| `KalmanParams.from_ridge(...)`, `kalman_grid_params(sigma2, ...)` | Frozen grid: `s0_side = sigma2/ridge_side`, `q_side = s0_side/365 * {0.25, 1, 4}`, `q_season_side in {0, s0_side}` (6 points). |
| `KalmanDiag.fit(X, y, known_ord, season, *, prior_offset=None, level=None, offset=None, snapshots_at=()) -> KalmanResult` | One scalar update per possession row, rows in nondecreasing date order; `z = y - prior_offset - level` (or `y - offset`). `KalmanResult.snapshot(day)` returns the strictly-earlier snapshot for a requested day. |
| `level_from_checkpoints(known_ord, Z, checkpoints)` | Per-row `a + Z.gamma` from the latest checkpoint with `checkpoint_ord <= known_ord`; rows before the first checkpoint fail closed. |

## Ridge: algorithm and conventions

- **Documented (spec-recommended implementation):** dense normal equations over
  active players only (nonzero weighted exposure, or `active` mask when given:
  length `P` = both sides, length `2P` = offense then defense), `[1, Z]`
  Schur-complemented out, Cholesky solves. Inactive/masked players get effect
  exactly 0. A rank-deficient weighted `[1, Z]` block (normalised Gram
  min-eigenvalue `<= 1e-10`, covering zero/duplicate/collinear columns) fails
  closed with `ValueError`; columns are never silently dropped. Note this is
  stricter than S06's drop-zero-columns suggestion: core spec section 3 says
  fail closed, and that governs. Callers (C4) must ensure each training slice's
  weighted context support is full rank (e.g. an overtime column with no
  weighted overtime rows in a slice will raise, by design).
- **Original (definitions, unit-weight case reduces to v1):**
  `exposure_* = sum_i w_i |X_ij|`, `diag_* = sum_i w_i X_ij^2`,
  `sigma2 = sum_i w_i r_i^2 / sum_i w_i` (no degrees-of-freedom correction;
  at `w=1` this is v1's `mean(resid^2)`), `n_eff = (sum w)^2 / sum w^2`
  (Kish; equals `n` at unit weights).
- **Centering convention (documented mapping to v1).** Returned effects are the
  raw minimiser. V1 `_solve_rapm` (behind `m12_luck.fit_effects`) subtracts,
  per side, the unweighted mean over training-used players, sets unused
  players to 0, and recomputes the intercept as the mean residual.
  `v1_centered` applies exactly that: `eff -= c_side` on active players
  (inactive set to 0), `intercept += c_off - c_def`, which preserves
  predictions on rows whose offense/defense shares each sum to one (every
  `build_fractional_design` row). When every appearing player is in the solve
  set the constants are numerically ~0 (`|c| <= 1e-14` in the tests below):
  summing the player FOCs and using the intercept FOC `sum w*r = 0` with
  per-row share sums of one gives `c_off = c_def = 0` identically. Prediction
  equivalence with v1 therefore holds on training rows and on fresh rows
  using only training-active players; on a hypothetical row containing a
  training-inactive player the raw and v1-centred predictions differ by
  `c_off*s_inactive_off - c_def*s_inactive_def` (with `c ~ 0` in the usual
  case), which is exactly the v1 convention's own behaviour.

## KalmanDiag: algorithm and conventions

- **Documented (S07 section 4(b), frozen spec):** state = residual delta per
  (player, side); entry `delta=0, P=s0_side`; lazy drift
  `P += q_side*days_since_last_touch + q_season_side*season_boundaries_since_last_touch`
  applied to both sides when a player is next touched on either side;
  per-possession scalar update with `h = +/-share` (duplicate columns in a row
  are summed first), `S = sigma2 + sum h^2 P`, `delta += h*P*v/S`,
  `P -= h^2 P^2/S`, `R = sigma2`, `z = y - prior_offset - (a + Z.gamma)` with
  `a, gamma` from the latest strictly-earlier weekly checkpoint (supplied by
  the caller, or built with `level_from_checkpoints`).
- **Original snapshot conventions:** a snapshot is as of the start of the day,
  before that day's entry/drift pre-pass updates, with variances drifted to
  the snapshot day; players never touched before the snapshot have
  `delta=0, P=s0_side` (entry prior), so mutating any same-day/future row
  cannot change a snapshot at all. The season used for drift-to-snapshot is
  that day's row season if the day has rows, else the last row strictly
  before it ("season in effect at start of day" from the row stream; a season
  boundary is counted at the first row of the new season).
- Diagonal `P` ignores cross-player covariance by construction (the
  `kalman-diag` comparison arm in PULSE terms, not a joint filter). No
  recentering is done inside the filter; callers recenter snapshots exactly
  as v1 does ratings if they want v1-style ratings.

## Verification (Experimental)

Tests (`tests/test_m12_v2_solver_683.py`, 15 synthetic tests, no data reads):

- **v1 equivalence** at `w=1, Z=None` on four random fractional designs built
  with `build_fractional_design` (balanced and exposure-skewed lineups,
  1- and 2-segment possessions, inactive players present): max raw-prediction
  difference vs `fit_effects` **1.3e-11**, max `v1_centered` effect difference
  **3.5e-12**, intercept difference **1.5e-12** (all far under the required
  1e-6); fresh-row predictions from training-active players also match.
- **Weighted context fit:** gamma/intercept recovery plus exact KKT checks of
  the stated objective, and manual recomputation of exposures/diag/sigma2/n_eff.
- **Decay:** exact `0.5**(age/h)` values, `None -> 1`, age `< 1` raises even
  with `half_life=None`, non-positive/non-finite half-lives raise.
- **Kalman:** static truth (200 days x 40 possessions, 50 players, ridges 100,
  sigma2 144) no-drift Kalman MSE **0.517** vs static ridge **0.496** (spec:
  "recovers a static truth like ridge"); drifting truth (linear drift scale
  10) `q_mult=4` Kalman MSE **7.36** vs static ridge **32.44** (0.23x;
  spec: tracked better); snapshot strictly-earlier under same-day/future
  mutation (bit-identical), changes under past mutation, bit-identical under
  rerun (determinism), season-boundary drift `q*days + q_season*boundaries`
  verified exactly, frozen grid values verified.

Commands (from the worktree): targeted suite 15 passed; full suite
**3141 passed, 6 skipped** (`-m pytest -q -p no:cacheprovider`, 185.28 s);
`ruff check .` clean; `ruff format --check .` clean (1245 files);
`mypy src` clean (319 files).

## Performance benchmark (Experimental)

`scripts/m12_v2_solver_benchmark_683.py --output <outside-repo path>` builds a
synthetic design shaped like a real residual window: 700,000 possessions,
2,000 player ids with 1,800 active per side, 909,875 segments
(1.30/possession), 9,792,856 nonzeros. Measured (seed 683):

| Fit | Seconds | Peak RSS (process high-water at fit end) |
| --- | --- | --- |
| unit weights, no context (= v1 config) | 1.57 | 1.748 GiB (1,876,377,600 B) |
| decay H365 weights + 8 context cols | 1.73 | 1.748 GiB |

Design build 0.52 s; peak before fits 1.09 GiB. Targets (< 20 s, < 3 GiB per
fit) met with wide margin. Report:
`/Volumes/Mini SSD/bil-m12v2-out/683/benchmark.json`, sha256
`4d5062fe83e38b37d58d015551842e4835ac706fbe5779c25173655bceaec6ad`.

Environment deviation/anomaly (honest note): the run above used
`OMP_NUM_THREADS=OPENBLAS_NUM_THREADS=MKL_NUM_THREADS=1`. Attempts with
2 threads on this machine (macOS, Python 3.14.3, scipy from the shared venv)
segfaulted inside `scipy.linalg.cho_factor` and again at interpreter exit
after the report was written (rc 139); the same Schur matrix loads and
Cholesky-factorizes cleanly in a fresh process, and the 150k-row two-fit
benchmark completed at 2 threads (0.15 s/fit). This looks like a local
BLAS/thread-pool environment fault, not a solver error; on the 1-thread run
both fits and the JSON completed before the exit abort. CI/Linux behaviour
was not observed here.

## Real-data smoke (Experimental, timing only)

Optional per the task prompt. Instead of the heavyweight v1 loader, two
seasons were read cheaply from the sibling C681 panel cache
(`/Volumes/Mini SSD/bil-m12v2-out/panel-cache/{2021-22,2022-23}.npz`, regular
season only; the cache was **not** sha-verified by this task, so this is a
timing/equivalence smoke, not a scored claim): 479,781 possessions, 711
players, 5,326,013 design nonzeros. Unit-weight fit 0.26 s (v1 `fit_effects`
LSQR also 0.25 s on the same design), decay-H365 + 8-column context fit
0.24 s, peak RSS 0.84 GiB. Max prediction difference vs v1 **1.4e-9**, max
centred-effect difference **4.3e-10** at real scale. Context gamma (decay fit):
`[1.296, -0.274, 0.516, 1.346, -0.187, -3.942, -27.49, -1.099]` for
`[offense_home, margin_clipped, period_2, period_3, period_4, overtime,
end_of_period, final_two_minutes]` — end_of_period near the frozen #607 head
value is a sanity signal only (that head was fit on these same seasons in a
different estimand; no selection claim). Report:
`/Volumes/Mini SSD/bil-m12v2-out/683/real-smoke.json`, sha256
`5f83ea9e87fb333e2dc5d2a37868d6e53c246447df24b90982fb2602d8bf8e7a`.

## Files

- `src/bil/models/m12_v2_solver.py` (new)
- `tests/test_m12_v2_solver_683.py` (new)
- `scripts/m12_v2_solver_benchmark_683.py` (new; refuses in-repo outputs,
  exclusive-create)
- `docs/research/m12-v2-solver-issue-683.md` (this note),
  `docs/agent-runs/2026-12-15-issue-683.md` (handoff)
- Outputs outside the repo under `/Volumes/Mini SSD/bil-m12v2-out/683/`.

## Risks / notes for C4

- Rank fail-closed on `[1, Z]`: weekly slices are large, but weighted support
  (decay weights never exactly zero) keeps this benign; a context column that
  is constant on a slice's support will raise rather than degrade silently.
- Decay strengthens effective shrinkage at fixed ridges (no renormalisation,
  frozen). Report `n_eff`/`sigma2` per checkpoint downstream.
- Kalman level (`a + Z.gamma`) must come from strictly-earlier checkpoints;
  `level_from_checkpoints` enforces `checkpoint_ord <= known_ord` per row but
  the checkpoint fits themselves must use `known_ord < checkpoint_ord`.
- Dense Gram memory grows as `(active players)^2`; at the full-history scale
  (several thousand active per side) re-measure before C4 scored runs.
