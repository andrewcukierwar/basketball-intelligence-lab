# Matched ten-arm reference for #729

On 2026-12-19, branch `codex/sub13-reference` based on `926925d`. Local implementation for #723, awaiting lead integration and independent review. No PR or deployment.

## Scope and decisions

`bil.evaluation.sub13_reference.matched_reference(data_root, fixture_dir, minutes)` returns predicted home margins keyed by integer game ID. Supply the challenger's complete earlier-only rotations, including fallbacks, keyed by `(int game_id, str team_id)` with integer player IDs. The caller owns the projection clock. This function requires exact team coverage and finite nonnegative minutes totaling 240 within 1e−8 per team. It never repairs missing rows.

The pinned #686 box loader includes the prior season for opening games. The schedule must match #536 by game, season and date. The replay verifies the #349 historical binding, exports, canonical pregame snapshots and #536 fixture. It checks every pure39 arm with its projected head, then the ensemble, for exact per-game parity before substituting minutes. The game coefficients apply to raw, pace-scaled differences with one frozen intercept. Unknown players receive each arm's frozen game replacement. Results and market lines are excluded from the predictor. Probability conversion stays with the lead's #570 evaluator.

## Verification

- Ran `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .` and `.venv/bin/mypy src`. All passed, including 339 source files checked by mypy.
- Ran `.venv/bin/python -m pytest -q tests/test_sub13_reference.py tests/test_m12_reference.py tests/test_m12_direct_margin_v2.py tests/test_m11_benchmark.py tests/test_m11_final.py`. All 78 tests passed, including a hand-calculated rotation change, future snapshot rejection, and opposite per-game errors with an unchanged mean.
- For the private parity run, used `.venv/bin/python` and the #536 fixture generated at `926925d`. Independently generated pure39 minutes with `darko.validation._load_all_logs_and_games`, `BoxIndex.build` and `project_minutes` on all assigned regular games for 2023–2025. Passed 7,360 team rotations to `matched_reference` and compared the result by ID to `ensemble_all_projected` with `np.array_equal`. All 36,800 arm margins and 3,680 ensemble margins matched exactly. The maximum absolute difference was zero in both Gold (2,455) and Silver (1,225). The first run's system timer failed after parity due to a sandbox restriction. A repeat using Python's monotonic clock exited cleanly in 12.2 s.
- No challenger scores or private outputs were produced. The lead owns the paired scoring, full integration tests, independent review, and GitHub updates.
