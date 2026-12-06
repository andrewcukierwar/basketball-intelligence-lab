# Handoff: PIPM pre-freeze fixes (#332 prerequisite)

- **Issue:** #332 (prerequisite fixes before the freeze); follows #331 (PR #399).
- **Branch:** `claude/issue-332-pipm-prefreeze`.
- **Trigger:** an independent cross-model review (Gemini) of the #331 ratings.

## Work done
- `T-luck` now divides box-log luck points by box-log own and opponent possessions (v1 used canonical possessions). It has a zero-possession guard and a test where the two ledgers differ.
- `check_complete` fails the build on NULL, non-finite or missing arm values. The only exemption is `refit` in seasons without a parent. The summary counts NULLs too.
- Added an explicit `LAST_LABEL_SEASON = 2022` guard on `refit` parents, with a test.
- The manifest records `opening_days`. The early-season team-shift summary measures days from opening day and covers defense.
- Rebuilt `data/processed/pipm-rating-v2` (private; contract `pipm-rating-issue-332-v2`; 18.7 s). Summary: `docs/research/pipm-rating-v2.json`. Docs: `docs/research/pipm-rating.md`, "v2 changes".

## Verification
- `uv run pytest -q`: 1218 passed, 15 skipped. ruff, the format check and mypy (strict) are clean.
- v1 → v2: only `classic_tluck` changed (max 4.53). Every other arm matches within 1e-13.

## Next
- Merge, then commit the #332 freeze record (manifest hashes of `pipm-onoff-v1` and `pipm-rating-v2`, plus the arms and predictor) before any 2023+ scoring.
- Score with the M11 harness, with a `carry.parquet` union for opening day and MP = 0 players.
