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

## Feature-panel opportunity checkpoint

Added `bil.models.skill_era.league_opportunity_summary`, a bounded helper over existing
`Appearance`/`Feature` contracts. It filters observations strictly before the requested date,
keeps fraction denominators distinct from per-36-minute exposure, and reports missing components
and zero-exposure observations separately. Empty earlier history carries an explicit
`no_prior_observations` fallback marker. No outcomes were loaded and no model was fit.

Verification: `PYTHONPATH=src /Volumes/Mini SSD/code/basketball-intelligence-lab/.venv/bin/pytest tests/test_skill_era.py tests/test_skill_history.py` — 17 passed; `git diff --check` passed. Commit remains pending because the isolated worktree index lock is outside the writable worktree.

Verified Ruff lint/format, mypy, and 26 focused tests on the final checkpoint. The two exact private artifact pins loaded 2,408 verified records. The loader preserves only the first and last evidence seasons because the processed ledger omits intermediate years. It reads the verified byte snapshot and exposes a continuous age on the Eastern origin date. The league/era panel and skill fit remain open.

Added prior-window league opportunity summaries against the existing Skills target contract. Fraction exposure is attempts and per-36 exposure uses the same minute units as scoring. The helper distinguishes missing components, zero exposure and empty windows, excludes dates on or after the origin and records the latest contributing date. Forty-four targeted age, league-era and frozen skill-history tests passed. Panel generation using the pinned box logs and age/era fits remain open.
