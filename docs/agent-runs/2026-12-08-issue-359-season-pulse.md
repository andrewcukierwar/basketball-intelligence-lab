# Agent run: Season PULSE build (#359)

- **Date:** 2026-12-08
- **Status:** Awaiting review
- **Related issues:** #359 (parent #357; spec #358; next #360, #361)
- **Branch / commit / PR:** `claude/issue-359-season-pulse`; build commit `8231a40`; PR to follow

## Objective and authorized scope

Build Season PULSE to the #358 specification:
- the walk-forward, player-grouped, cross-fitted four-model prior;
- prior-informed single-season stint RAPM with REML penalties;
- M11 daily outputs, ablation arms, the falsification table and tests.

This is part of the user's overnight M11b authorization. No EPM or published PULSE output was used.

## Work completed

- New package `bil.models.pulse`:
  - `ridge`: Gram-block solvers and REML.
  - `features`: 50 box and zone features.
  - `prior`: cross-fitted Ridge, LightGBM, XGBoost and CatBoost.
  - `season`: parents, targets, arms, outputs and the CLI.
- `pulse` extra: catboost, lightgbm, xgboost (Python ≥ 3.12 marker) and scikit-learn. CI installs it.
- README and CLAUDE.md sync lines are updated. README notes `brew install libomp` on macOS.
- Spec amendments:
  - "Amended at #359" before any fit: the §3.3 features and the §3.9 dependency policy.
  - After the build: the `prior-ridge-lgbm` ablation in §7.
- Build `data/processed/pulse-season-v3` (private).
- [docs/research/pulse-season.md](../research/pulse-season.md) and aggregates in `pulse-season-v1.json` via `scripts/gen_pulse_season_summary.py`.

## Key decisions and discoveries

- **scipy heap corruption.**
  - `scipy.linalg.cho_factor(lower=True)` (scipy 1.18.1, Accelerate) corrupts the heap on large SPD matrices. I reproduced it on random matrices around n = 6,000: the values were correct, then a later GC segfaulted.
  - It silently damaged some long-run targets in the first build, `pulse-season-v1`, and collapsed the prior spread in six seasons. That build is invalid; `pulse-season-v2` and `-v3` are the corrected builds.
  - The fix calls LAPACK `dpotrf` and `dpotrs` directly.
  - **Follow-up to consider:** `bil.models.lebron.rapm` uses `cho_factor` with the upper triangle. That path did not reproduce the crash, but it shares the library.
- **Falsification fired.** The four-model stack's pooled prior RMSE against R(t+1), 2008–2022, beats ridge-only. It is slightly worse than ridge + LightGBM on both sides (O 1.107 vs 1.100, D 0.927 vs 0.925). Per #359, the stack stays primary, and `prior-ridge-lgbm` is registered as an arm and §7 ablation.
- **Earlier diagnosis, ruled out.** Per-season shifts in the opponent-context features looked suspicious at first. Season-centering or dropping them made no material difference once the solver was fixed, so the feature set is unchanged.
- **Issue text versus spec.** Module, path and clock names follow the governing spec and the new-directory-per-build rule. See the results doc.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1404 passed, 3 skipped (before the summary script; rerun before the PR) |
| `uv run ruff check .`, `ruff format --check .`, `mypy src` | Pass |
| Build v3 | Exit 0, 564 s, peak RSS 3.78 GB, clean tree at `8231a40` |
| Determinism | v2 and v3 outputs are byte-identical for the shared arms and `priors.parquet` |
| M11 `checked_snapshot` | Pass for all six model IDs on four dates |
| CI on Python 3.12 Linux with the `pulse` extra | Pending (the PR) |
| Independent review | Pending |

## Blockers and remaining risks

- The margins of the stack-versus-ridge+LightGBM comparison are small and have no interval. #361 decides the question in Gold.
- The 2004–06 parents are in-sample by design (spec §3.2). Their ratings are excluded from any out-of-sample claim.
- The Linux wheels for XGBoost and CatBoost are confirmed only once CI passes.

## Next actions

1. Run the independent review, then fix any blockers. Then open the PR, wait for CI, merge and close #359.
2. #360 Current PULSE: synthetic-recovery gate first, then the diagonal MLE, the block Kalman and the rolling prior. The rolling prior needs date-level zone data.
3. #361: freeze first, then M11 scoring of all six Season PULSE arms and the Current arms.
