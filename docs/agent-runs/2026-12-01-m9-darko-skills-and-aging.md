# Agent Run Handoff — M9.1–M9.3 DARKO Methodology, Kalman Box-Skill Engine & Aging Ablation

- **Date:** 2026-12-01
- **Issues:** `#296` (M9.1), `#297` (M9.2), `#298` (M9.3); Parent `#45` (M9)
- **Branch:** `antigravity/m9-darko-skills-and-aging`

## Work Done

- **#296 (M9.1):** Wrote complete primary-source methodology specification & unknowns register in `docs/research/darko-methodology.md` (strictly separating Documented, Inferred, Experimental, and Original choices; zero DARKO-label training).
- **#297 (M9.2):** Implemented per-stat Bayesian Gaussian Kalman box-skill filter in `src/bil/models/darko/kalman_skills.py` with exposure-scaled observation variance `R_t`, within-season daily drift `q_day`, offseason variance inflation `q_off`, offseason mean reversion `rho_off`, explicit posterior variance `P_t`, and chronological predictive-NLL MLE fitting.
- **#298 (M9.3):** Implemented chronological quadratic aging curves in `src/bil/models/darko/aging.py` using the verified `#217` player age ledger and ablated against the no-aging Kalman baseline via `src/bil/models/darko/run_skills_benchmark.py`.
- **Chronological 2018–25 Benchmark (`data/processed/darko/m9_skills_benchmark_v1.json`, fit strictly on `< 2023-07-01`, scored on held-out `2023-10-01..2025-07-01`, `n = 56,190` player-games):**
  - **13 / 13 features:** Kalman beat both `last_10` and `career_to_date` exposure-weighted RMSE on every single canonical box feature.
  - **Uncertainty calibration:** Standardized residual variance `z_var` landed in **`0.9467`–`1.0797`** across all 13 features (`dreb_per_36 = 1.0036`, `fg3_pct = 1.0036`, `ft_pct = 0.9995`).
  - **#298 Aging falsifier verdict:** Adding explicit aging drift to the Kalman predict step improved NLL on only `4/13` features and RMSE on `6/13` features (`±0.0001–0.0008` NLL). Per the `#298` falsifier, we **retain the simpler no-aging Kalman transition (`params_no_age`)** for M9.4 Box DPM while keeping chronological `age` available as a Box DPM feature.

## Verification

- `uv run pytest tests/test_darko_skills.py tests/test_audit_checkpoint2_lineage.py -q`: **10 passed**
- `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src/bil/models/darko/`: clean.
