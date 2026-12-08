# Agent Run Handoff — Issue #413 Dated Draft-Slot Source for xPM Demographic Prior

- **Date:** 2026-12-07
- **Branch:** `antigravity/issue-413-draft-slot-source`
- **Issue:** `#413` (parent `#350`; found during `#353`)

## Objective

Unblock `#413` by selecting an ADR-0051-compliant public draft-slot source covering 2004–26 rookies (no Kaggle or signed-in access), pinning it with immutable SHA-256 receipts under `data/raw/`, implementing a leak-free reader with unit tests, and documenting rights/robots/receipts.

## Work Completed

1. **Source selection & immutable pinning (`data/raw/nba-draft-2026-12-07/`):**
   - Selected `sportsdataverse/sportsdataverse-data` release `nba_stats_draft` (`draft_1997.parquet`–`draft_2026.parquet`, 30 files, 1,773 unique drafted players covering the 1996–2025 NBA drafts), authorized under ADR-0051 as an open GitHub mirror (MIT / CC BY 4.0 repo license; private noncommercial research with attribution; zero redistribution; zero NBA.com scraping or signed-in downloads).
   - Captured and pinned all 30 Parquet files, `release-listing.json`, and `manifest.json` (`0444` immutable files, manifest SHA-256 `67a7296d213539ea1f215df4f76b0d35d77e68d82d40b3c52cb938d4dc8d891b`).
   - Verified coverage against all 2003–26 BIL box-log players (`2,386` total):
     - **2004–26 rookies (`1,921` players):** `308` lottery, `874` later pick, `739` undrafted, **`0` missing** (`100.0%` coverage).
     - **2023–26 evaluation-era rookies (`305` players):** `42` lottery (42/42), `129` later pick, `134` undrafted, **`0` missing**.
     - **Pre-1996 veterans (`109` players):** cleanly classified as `"missing"` (never falsely labeled `"undrafted"`).
     - **Leak-guard rejections (`draft_year > debut_season` or `known_as_of > debut_date`):** `0`.
2. **Leak-free reader & tests:**
   - Added `src/bil/data/draft_history.py` (`capture_draft_history`, `verify_manifest`, `draft_coverage_years`, `load_draft_history`, `classify_draft_slot`, `draft_known_as_of`, `DEFAULT_DRAFT_DIR`). Enforces exact COVID-shifted draft dates (`2020-11-18`, `2021-07-29`) and conservative `YYYY-07-01` for June drafts, lower and upper covered draft-year bounds (`1996..2025`), symmetric pre-draft `known_as_of` guards, SHA-256 manifest verification, unconditional path-traversal guards, atomic immutable writes, and redirect-checked URL allow-listing.
   - Added `build_crosswalk_from_draft_history` in `src/bil/models/darko/rookie_prior.py` (direct NBA `player_id` join, scanning all rosters up to the latest debut season while strictly filtering per-player rows to `season <= debut_season`, preserving `#307` backwards compatibility).
   - Added 9 offline unit tests in `tests/test_draft_history.py` (covering COVID draft dates, draft-and-stash, lower/upper draft-window bounds, earlier-season roster scanning, duplicate `person_id` handling, tampering/traversal, URL allow-listing, and immutable writes).
3. **Documentation & Independent Review:**
   - Recorded source, rights/robots (ADR-0051), coverage, and SHA-256 receipts in `docs/data-sources.md`.
   - Fresh-context independent review caught 2 blockers (earlier-season roster scanning in `build_crosswalk_from_draft_history` and missing upper bound `max_covered_draft_year` in `classify_draft_slot`) plus hardening items; all fixed, tested, and verified on real `2003–26` `BOX_PINS` data.

## Verification

- `uv run python -m bil.data.draft_history verify --dir data/raw/nba-draft-2026-12-07`: `Verified 32 files; loaded 1773 unique drafted players.`
- `uv run pytest tests/test_draft_history.py tests/test_darko_followups.py -q`: `14 passed`
- `uv run ruff check src/bil/data/draft_history.py src/bil/models/darko/rookie_prior.py tests/test_draft_history.py`: clean
- `uv run ruff format --check src/bil/data/draft_history.py src/bil/models/darko/rookie_prior.py tests/test_draft_history.py`: clean
- `uv run mypy src/bil/data/draft_history.py src/bil/models/darko/rookie_prior.py`: clean

## Remaining Work (Unblocked Once `#353` Merges)

- `#353` (`claude/issue-353-xpm-features`) is currently finishing its `xpm-rapm-v2` build and has not yet merged `src/bil/models/xpm/features.py` into `main`.
- Once `#353` merges to `main`, wire `bil.data.draft_history.load_draft_history` + `classify_draft_slot` into `src/bil/models/xpm/features.py`'s `load_attributes`, rebuild `data/processed/xpm-prior-v3` and `data/processed/xpm-rolling-v2`, rerun the `#353` demographic falsification with draft slot included, and close `#413` before the `#355` freeze.
