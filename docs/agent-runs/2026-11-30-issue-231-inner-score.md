# Issue #231 inner score handoff

- Objective: finish the synthetic inner scoring adapter and verify chronology/key gates before any outcome access.
- Changes: committed `final_history_inner_score.py` and focused synthetic canonical-key tests. The adapter validates the eight ordered receipts and forecast key projections before querying outcomes; receipt/prediction pins and deterministic registered selection remain enforced.
- Verification: `PYTHONPATH=src .venv/bin/pytest -q tests/test_rapm_final_history_inner_score.py tests/test_rapm_final_history_selection.py` (7 passed); Ruff and mypy passed for the adapter/tests.
- No real archive values, fits, GitHub mutations, or pushes were performed.
- Commit: see branch `codex/issue-231-inner-score`.

Extended the synthetic verification through two generated Parquet seasons, all eight pinned forecasts, the actual exact-key SQL outcome join, and deterministic selection output. Corrupting the last prediction file now verifies that no block's outcome query runs. All three scorer tests passed.
