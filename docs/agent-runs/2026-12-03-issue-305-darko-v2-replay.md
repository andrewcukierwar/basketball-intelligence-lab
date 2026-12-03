# Agent Run Handoff — Issue #305 (M9.6 DARKO v2 Replay & Daily Calibration)

- **Date:** 2026-12-03
- **Branch:** `codex/305-darko-benchmark`
- **Issue / PR:** `#305` / PR `#310`

## Objective

Complete `#305` (M9.6) on top of commit `21413c4`:
1. Reproduce v1 (`df2665d`) bit-for-bit first.
2. Execute the v2 corrected-fold & daily-calibration replay (`data/processed/darko/m9_dpm_validation_v2.json`).
3. Report all selection changes, matched possession/margin/log-loss/calibration comparisons with paired CIs, provenance labels (`previously inspected` for 2023–25 including the M9.3 age ablation, `development_exposed` for 2025–26), and archived cutoffs/digests.
4. Obtain independent review, verify CI, and merge PR `#310`.

## Work Done

- **v1 Reproduction (`df2665d`):** Ran `bil.models.darko.validation` from a clean detached worktree at `df2665d` (`550.06s`) and verified exact bit-for-bit parity with `data/processed/darko/m9_dpm_validation_v1.json` on all metrics, selections, contrasts, and diagnostics (excluding runtime/peak memory).
- **v2 Replay (`21413c4`):** Ran `uv run python -m bil.models.darko.validation --output data/processed/darko/m9_dpm_validation_v2.json` (`863.06s`, peak `3,448.9 MiB`).
- **Documentation:** Published [docs/research/darko-dpm-validation-v2.md](../research/darko-dpm-validation-v2.md) and linked it from [docs/research/darko-dpm-validation.md](../research/darko-dpm-validation.md).

## Key Findings & Decisions

- **Development selection change:** Clean per-fold Kalman parents and actual pandemic-shifted cutoffs (`2021-07-21`, `2022-06-17`, `2023-06-13`) kept `gbdt_i150` and `(6000, 12000)` but shifted the selected temporal decay from **`H365` → `H730`** (`14,076.4731` vs `14,076.5081` pre-2023 dev possession MSE).
- **Possession MSE vs `ei_daily`:** `darko_dpm_daily` (`H730`) beat frozen `ei_daily` with 95% CIs strictly below zero on **both** 2023–25 Gold (`-1.5784 [-2.9250, -0.2643]`) and 2025–26 Silver (`-2.1423 [-4.0690, -0.1731]`).
- **Daily vs. Block margin head (identical outer ratings, minutes, pace):** Walk-forward daily pre-2023 calibration (`b = 0.8690`) statistically significantly beat block calibration (`b = 0.8428`) on both cohorts (`-0.0154` RMSE / `-0.00094` log loss on 2023–25; `-0.0205` RMSE / `-0.00100` log loss on 2025–26; all game and week 95% CIs `< 0`). Retain the daily head for standalone DARKO calibration while continuing to report the shared `#39` head (`b = 0.9504`) alongside it.

## Verification

- `uv run pytest tests/test_darko_dpm.py tests/test_darko_skills.py -q`: `9 passed`
- `uv run ruff check .` & `uv run ruff format --check .`: clean
- `uv run mypy src`: `Success: no issues found in 146 source files`
- Fresh-context independent review completed before PR `#310` merge.

## Next Actions

- Proceed to `#170`/`#240` (availability-aware minutes/rotations) or `#306`–`#309` (DARKO follow-up experiments benchmarked against `m9-darko-dpm-validation-v2`).
