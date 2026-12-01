# Agent Run Handoff — Issue #218 Daily Expected Impact Backtest & Results

- **Date:** 2026-11-30
- **Issue:** #218 (`[M5+] Diagnose impact identifiability, centering and cold-start shrinkage`)
- **Branch / Worktree:** `antigravity/issue-218-daily-backtest` (`/private/tmp/bil-antigravity-218`)
- **Executable Commit:** `564865c54d8323f52e8b9a29d7a17e0fc5965102`

## Work Done
- Completed the `#218` daily backtest runner (`src/bil/models/impact_daily_reference.py`, `src/bil/models/impact_daily_run.py`) and independent scorer (`src/bil/models/impact_daily_score.py`) plus synthetic unit tests (`tests/test_impact_daily_reference.py`, `tests/test_impact_daily_score.py`).
- Obtained fresh-context independent pre-run review on commit `688e76e`, resolved 1 verification blocker in `verified_daily()` (monotonic dates, full season `game_id` coverage, shape/finiteness checks, opening-date check), aligned K0 target centering with `#28`, and added separate pinned K0 target artifacts (`k0-target-{season}.npz`), committed as `564865c`.
- Ran `freeze_daily` across 416 daily cutoffs (205 in 2023–24, 211 in 2024–25; 356.5 s) with exact `0.000e+00` possession parity against `#129`, `2.0e-06` margin parity, and exact `0.0` cold negative controls (`index.json` SHA-256 `ef2a6375...`).
- Ran independent `score_daily` (3.4 s; `scores.json` SHA-256 `40d04357...`) and published `docs/research/impact-identifiability-results.md` and `EXP-0030` in `docs/experiment-log.md`.

## Key Results & Decisions
- **`shrinkage`:** `retain_incumbent` — worsened pooled regular-season possession MSE by `+0.1219` (game CI `[+0.0154, +0.2278]`, week CI `[+0.0263, +0.2230]`), both seasons worse (`+0.1286`, `+0.1151`), and worsened pregame margin RMSE by `+0.0089`.
- **`cold`:** `retain_incumbent` — failed the `>= 100` distinct treated games/season support floor (`73` in 2023–24, `75` in 2024–25) under daily cadence, despite a strong treated-possession MSE gain of `−6.6709` (game CI `[−10.7863, −2.3479]`, week CI `[−9.7159, −1.3843]`) and opening K0 total RMSE gain of `−0.0274`. Re-evaluation requires a separately preregistered pregame minutes source (`#170`) that supports cold players.

## Verification
- `ruff format --check .`, `ruff check .`, `mypy src` (127 files): all passed.
- `pytest -v tests/test_impact_daily_reference.py tests/test_impact_daily_score.py tests/test_impact_shrinkage.py`: 11 passed.
- Independent pre-run review (`688e76e`) and post-run report review completed before PR merge.

## Next Actions
- Proceed to Issue #239 (`[M4+] Historical Estimated Skills context study`) to finish the remaining unblocked R1++ modeling prerequisite for `#226`.
