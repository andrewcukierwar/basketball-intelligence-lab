# Agent run: bpm-freeze-v2 and the v4 rescore (#414, #430)

- **Date:** 2026-12-08
- **Status:** Complete, pending review and merge
- **Related issues:** #414 (remaining scope), #430 (path updates); depends on #403 (merged, ADR-0058)
- **Branch / PR:** `claude/issue-414-bpm-freeze-v2`. The freeze is committed at `eef948c`; PR to follow.

## Work completed

- **#430.** `bil.models.bpm.validation` and `report` now target `bpm-rating-v4`, `bpm-rating-v4.json` and `bpm-freeze-v2.json`.
  - The v4 build-commit note is `da8242d`, with squash `3b7e900`.
  - The default run directory is `bpm-validation-v2`.
  - The record carries `supersedes` and `rescore_disclosure` fields, and the shared-view description now includes #403's diagnostics.
  - `report` also summarizes `context_calibrated` and the decomposition when present.
  - Tests: the v1 freeze test now reads `bpm-freeze-v1.json` explicitly (it is still verified at `ac28c26`), the record test uses the v4 names, and the report test covers the calibrated view.
- **#414.**
  - `bpm-freeze-v2.json` was written by `validation freeze` and committed (`eef948c`) and pushed before scoring.
  - `score` and `shared` then ran under it into the private `data/processed/bpm-validation-v2`.
  - `report` wrote `docs/research/bpm-validation-v2.json`.
  - The v2 section is in `bpm-validation.md`, and the ADR-0055 amendment is updated.

## Results

- **No verdict changed.** Every ablation and head-to-head keeps its v1 verdict in both cohorts and all periods. The largest change in a paired delta is 0.019, and native `bpm2` MSE moved by at most 0.02.
- **Shared `context_matched` MSE** is within 0.01 of v1: centering absorbs the L̄ level shift.
- **#403 decomposition.** `bpm2` has the largest centering offset among the shared arms (Gold mean error −5.35). In the calibrated view, which is secondary and caveated, Gold MSE is 14,267.61.

## Verification

| Check | Result |
| --- | --- |
| `pytest -q` at `eef948c` | 1423 passed, 4 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| `check_freeze` (inside `score` and `shared`) | Passed against v4 and `bpm-freeze-v2` |
| Independent review (Opus, high effort) | No blockers; `check_freeze` re-verified at head; all numbers checked |

## Notes

- #431 item 1, the guard for an empty `tg` in `ASOF_CUTOFFS_SQL`, was deliberately *not* bundled. Editing `rating.py` would break v4's manifest code hash and this freeze. It stays a documented no-op until a future rating build.
- Every 2023–26 outcome had been seen under v1, so v2 is a robustness check, not fresh evidence. This is disclosed in the freeze record's `rescore_disclosure`.
- **Erratum:** the record's `spec_amendment` field repeats v1-era "no outcome scored" wording. It is generated inside the closure, so reword it at the next freeze.
- **Review:** an independent Opus review (high effort) found no blockers. Its four wording fixes and the stale-note suggestions are applied.
