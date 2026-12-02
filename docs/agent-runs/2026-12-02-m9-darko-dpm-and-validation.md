# Agent Run Handoff: M9.4 & M9.5 — DARKO Box DPM, Decayed On-Court DPM & Validation

**Date:** 2026-12-02  
**Branch:** `antigravity/m9-darko-dpm-and-validation`  
**Issues:** `#45` (M9 parent), `#299` (M9.4), `#300` (M9.5)  

## Objective
Complete Track 3 / M9 (`#45`): implement DARKO Box DPM (Ridge + GBDT + Blend) and exponentially decayed prior-informed on-court DPM with posterior uncertainty (`#299`), and execute a strictly chronological zero-leakage validation benchmark against the frozen daily EPM incumbent across 2023–25 (`gold`) and 2025–26 (`silver`, `development_exposed`) (`#300`).

## Work Done
- **M9.4 (`#299`):** Implemented `src/bil/models/darko/dpm.py` (`KalmanSkillTracker`, pure-NumPy `RidgeModel`, `GBDTModel`, `BoxDPMFit`, `DPMSnapshot`, `fit_box_dpm`, `predict_box_dpm`, `fit_dpm_as_of`, `predict_dpm_possessions`) with zero new external dependencies (`pyproject.toml` untouched) and updated `src/bil/models/darko/__init__.py`.
- **M9.5 (`#300`):** Implemented `src/bil/models/darko/validation.py`, ran the full 2018–2026 chronological benchmark (`534.28s`, saved to `data/processed/darko/m9_dpm_validation_v1.json`), and published `docs/research/darko-dpm-validation.md`.
- **Tests:** Added `tests/test_darko_dpm.py` covering incremental Kalman tracker parity with `project_skills_as_of`, Ridge/GBDT/Blend recovery and cold-start variance scaling, strict temporal leakage guards, and posterior uncertainty shrinkage with on-court exposure.

## Key Decisions & Tradeoffs
- **Pure-NumPy Ridge & GBDT:** `scikit-learn` is intentionally absent from `pyproject.toml`; implementing deterministic exposure-weighted Ridge and L2-regularized histogram GBDT directly in NumPy kept dependencies clean and CI fast while achieving strong pre-2023 CV (`gbdt_i150` beat best Ridge by `-0.1152` Total RMSE).
- **Pre-2023 selection only:** Selected `gbdt_i150` + `H365` (365-day exponential half-life) + `(6000, 12000)` strictly on pre-2023 folds (`< 2023-07-01`) against independent `#28` multi-season RAPM targets — zero DARKO/EPM labels used.
- **Honest reporting of both calibrations & negative uncertainty finding:** Reported both coarse pre-2023 block calibration (`darko_dpm_daily`) and matched `#39` calibration (`darko_dpm_ei_calib`), and documented why unconditional Jan→Apr rating shift correlates negatively with `dpm_total_std` (Quartile 4 contains inactive/injured players who accumulate zero new games).

## Verification Results
- `uv run ruff check src/bil/models/darko/ tests/test_darko_dpm.py`: passed
- `uv run ruff format --check src/bil/models/darko/ tests/test_darko_dpm.py`: passed
- `uv run mypy src/bil/models/darko/`: `Success: no issues found in 6 source files`
- `uv run pytest tests/test_darko_dpm.py tests/test_darko_skills.py tests/test_audit_checkpoint2_lineage.py -q`: `14 passed`
- **2023–25 Gold (`2,455` games):** `darko_dpm_daily` beat `ei_daily` by `-1.6130` possession MSE (`[-2.8452, -0.3655]`); under matched `#39` calibration, beat `ei_daily` by `-0.0565` RMSE (`[-0.1033, -0.0080]`) and `-0.00234` log loss.
- **2025–26 Silver (`1,225` games, `development_exposed`):** `darko_dpm_daily` beat `ei_daily` by `-1.5459` possession MSE; under matched `#39` calibration, beat `ei_daily` by `-0.0575` RMSE and `-0.00472` log loss (`[-0.00921, -0.00013]`).

## Next Actions
- Complete fresh-context independent review, open PR closing `#299` and `#300`, verify green CI, squash-merge, and close `#45` (M9).
