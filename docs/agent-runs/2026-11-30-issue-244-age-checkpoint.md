# Issue #244 age checkpoint — 2026-11-30

Implemented a receipt-checked consumer loader for the private #217 processed age artifact.
`load_pinned_age_records` verifies the pinned manifest and parquet SHA-256 receipts, validates
the artifact identity/evidence tier, and reconstructs `AgeRecord` values without reading game
outcomes or external data. Existing `age_years` remains the policy boundary: it fails closed for
`missing` and `conflict`, requires an Eastern-aware origin, and only strict-checks known-at when
requested; historical use is retrospective capture-bound and is not represented as publication
availability.

Synthetic coverage verifies verified/missing/conflict statuses and both receipt failures.

Verification: `PYTHONPATH=src /Volumes/Mini SSD/code/basketball-intelligence-lab/.venv/bin/pytest tests/test_player_identity.py` — 26 passed. `uv run` was unavailable because the sandbox could not resolve PyPI while creating the isolated environment.

Commit: pending.

Verified Ruff lint/format, mypy, and 26 focused tests on the final checkpoint. The two exact private artifact pins loaded 2,408 verified records. The loader preserves only the first and last evidence seasons because the processed ledger omits intermediate years. It reads the verified byte snapshot and exposes a continuous age on the Eastern origin date. The league/era panel and skill fit remain open.
