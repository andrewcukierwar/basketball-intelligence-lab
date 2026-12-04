# Agent Run Handoff — Issue #283 (Checkpoint 2 Separate Calibration Scorer & Falsification Engine)

- **Date:** 2026-12-03
- **Branch:** `antigravity/issue-283-checkpoint2-scorer`
- **Issue:** `#283` (parent `#212`)

## Objective

Implement and verify the separate Checkpoint 2 receipt verifier, cohort metric scorer, and falsification verdict engine specified in `docs/research/epm-checked-calibration-protocol.md` without modifying `#44`, `#226`, or any frozen reference head.

## Work Done

- **Implemented `src/bil/models/epm_calibration_scorer.py` (`epm-checked-calibration-scorer-issue-283-v1`):**
  - Verifies every scheduled game's control and candidate receipts via `verify_pretip_head`, enforcing identical `parent_sha256`, `origin_at`, `schedule_sha256`, and a required 64-hex SHA-256 `player_artifact_sha256` across arms (`player_and_possession_invariant = true`, box-only boundary explicitly separated from live on-court readiness).
  - Enforces a single frozen calibration head across the cohort (`single_frozen_head_across_cohort`: identical control, candidate, team, and HCA heads; no in-cohort refits) and fails closed on duplicate receipts for the same scheduled game.
  - Retains all missed-origin and rejected scheduled games in the full schedule denominator (`verified_paired_games + missed_origin_games + rejected_receipt_games == scheduled_games`) while reporting `out_of_denominator_receipts` separately.
  - Requires and verifies matched `team_daily` and `hca` comparators; computes margin RMSE/MAE, win log loss/Brier, logistic calibration intercept/slope + decile reliability, nominal 80% margin interval coverage, Monday-week slope 95% CIs (`2,000` draws, seed `39`), and paired game/week 95% CIs against frozen `#39` control, daily team ridge, and HCA.
  - Implements `evaluate_checkpoint2_verdict` enforcing all registered falsifiers (`prospective`, `player_and_possession_invariant`, `single_frozen_head_across_cohort`, `coverage >= 95%`, `verified_games >= 300`, `weeks >= 8`, `0.85 <= slope <= 1.15`, game & week 95% log-loss CI uppers `< 0`, week 95% RMSE CI upper `<= +0.05`, `team_parity_rmse`, `team_parity_log_loss`, and `hca_floor_reported`) and defaulting to `retain_frozen_head`.
- **Added unit & adversarial leakage tests in `tests/test_epm_calibration_scorer.py`:**
  - Passing 400-game / 9-week prospective cohort returning `advance_box_only_head_review`.
  - Post-tip witness rejection, mismatched raw-parent rejection, duplicate-receipt equivocation fail-closed, missed-origin and out-of-denominator accounting preserving the exact denominator sum.
  - Mid-cohort refit rejection (`single_frozen_head_across_cohort = False`), missing `player_artifact_sha256` rejection, and missing `team_raw` comparator rejection.
  - Falsifier unit tests covering team-parity failure, slope-band miss (`1.22`), and inconclusive log-loss CIs spanning zero forcing `retain_frozen_head`.
- **Verified exact parity on the pinned 2024–25 transfer replay (`retrospective_development_verification`):**
  - `1,225 / 1,225` verified games across `25` weeks reproduced `docs/research/epm-checked-calibration-protocol.md` identically (`control`: `14.4237` RMSE, `0.623157` log loss, `1.1371` slope, `79.02%` 80% cov; `candidate`: `14.4230` RMSE, `0.622260` log loss, `0.9969` slope, `81.71%` 80% cov; week log-loss CI `[-0.003090, +0.001259]`; `verdict = "retain_frozen_head"`, failing `prospective_evidence_mode`, log-loss/RMSE CIs, and team parity).
- **Updated `docs/research/epm-checked-calibration-protocol.md`** with the Checkpoint 2 scorer contract and parity verification.

## Verification

- `uv run pytest tests/test_epm_calibration_scorer.py tests/test_epm_calibration_registration.py -q`: `26 passed`
- `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`: clean (`612` files, `152` source files)
- `uv run python -m bil.models.epm_calibration_scorer`: exact parity with `#283` transfer table (`retain_frozen_head`).

## Next Actions

- `#283` engineering (Checkpoint 1 guard + Checkpoint 2 separate scorer & verdict engine) is complete; the frozen `#39` head remains retained until an independently witnessed 8-week / 300-game prospective box-only or `#167` on-court cohort is registered and scored.
