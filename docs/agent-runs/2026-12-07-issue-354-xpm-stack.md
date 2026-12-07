# Agent run: xPM stack, centering and game-forecast layer (#354)

- **Date:** 2026-12-07
- **Status:** Awaiting review
- **Related issues:** #354 (parent #350), #351 (spec), #352, #353
- **Branch / commit / PR:** `claude/issue-354-xpm-stack` from `origin/main` at c28956e. No push, no PR (not authorized). Build code commit `71db0c9`.

## Objective and authorized scope

Implement the future-margin-tuned stack (season-ahead and in-season, dated parents, `stack-poss` comparator, RAPM-arm refits), the preregistered stability rule and ridge remedy, possession-weighted zero-centering, the team-game forecast layer (overlap-load, overlap-cos, overlap-off; B2B −1.70, b̂, off), M11-schema daily ratings and forecasts, with tests and documentation. No scoring of any outcome dated 2023-07-01 or later. No edits to the frozen `lebron`, `pipm`, `bpm`, `darko`, `rapm` packages, `bil.evaluation`, or #352 and #353 modules.

## Work completed

- New modules `src/bil/models/xpm/stack.py` (Gram-based NNLS, dated parents, stability, ridge selection), `forecast.py` (centering, snapshots, team sums, replacement, penalties, B2B arithmetic, γ fit), `stack_data.py` (games, #39 projections, cutoff tables, possession counts, snapshots), `stack_build.py` (designs, features, Grams, forecast rows, M11 rating writer), `stack_run.py` (driver and CLI).
- Tests `tests/test_xpm_stack.py`, `tests/test_xpm_forecast.py` (29 tests, synthetic).
- `docs/research/xpm-stack.md`, `docs/research/xpm-stack-v1.json` (parameters and aggregates), this handoff.
- Private build `data/processed/xpm-stack-v1/` (92 MB): eight rating files in the M11 canonical interchange, `team_game_forecasts.parquet`, `parameters.json`, `manifest.json`. A scratch canonical-Npos sensitivity build and a first scratch build were deleted.

## Key decisions and discoveries

- **Npos uses box-log possessions for every season, not canonical rows** (spec text says canonical). Canonical rows are only 0.85 to 0.86 of box possessions, which would mis-scale the 14 canonical seasons against three box-only seasons and against the frozen pace. `--npos canonical` keeps the literal reading; sensitivity is in the doc.
- **The in-season margin-tuned stack is unstable** under the preregistered rule (`P_D` and `B90_D` of `xpm`); the possession-tuned stack is stable. The ridge remedy was applied to the in-season stack of every arm and both objectives. The inner-fold score kept improving up to the grid edge (strength 100), so the regularized parents are almost the 2022-23 weights; it changes no evaluation-season output.
- **`overlap-load` fits γ = 0 in every arm** (unconstrained estimates are negative); `overlap-cos` fits γ′ about 20 to 40. The primary game layer therefore equals `overlap-off` on these fits.
- b̂ is −2.05 (in-season) and −1.99 (season-ahead) for the 2022-23 parent, against X2's −1.70; h is 2.46 and 2.44 per 100.
- Pooled pre-2023 inner folds show no material difference between objectives (under 0.5%).

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 1357 passed, 16 skipped |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 758 files already formatted |
| `uv run mypy src` | Success: no issues found in 203 source files |
| `python -m bil.models.xpm.stack_run <data> <data>/processed/xpm-stack-v1` | Completed in 26.7 s, peak RSS 3.9 GB |
| M11 loader on `ratings_xpm`, `ratings_static`, `ratings_stack-poss` | `canonical_parquet` and `checked_snapshot` accepted all three (2024-01-15 snapshot) |

No independent reviewer has run on this diff.

## Blockers and remaining risks

- Independent review is outstanding (AGENTS.md requires it for material changes).
- The ridge selection is at the grid edge and anchored to a parent that saw the fold test seasons; flagged, not tuned further.
- `gt-weight` and `foul-wide` are not built (they need RAPM arms #353 did not produce).
- No 2023+ outcome has been scored; the #355 freeze must hash this build's manifest and `docs/research/xpm-stack-v1.json`.

## Next actions

1. Independent review of the diff, then remediate.
2. #355: freeze record (arm manifests, parameters from `xpm-stack-v1.json`), then evaluation through the M11 harness (`m11_run --adapter xpm`, replacement −2). Forecast signal plus `home_edge_points` feeds the native game view.
3. Optionally build `gt-weight` and `foul-wide` RAPM arms if #355 wants those sensitivities.
