# 2026-12-08 — #424 Decouple the xPM freeze closure from BPM and PIPM

**Objective:** #424 (parent #350). BPM or PIPM edits must not break xPM's freeze test, and `check_freeze` must stay strict.

## Work done

- New neutral module `src/bil/evaluation/freeze.py` with `import_closure(roots)`, `level_heads`, `needed_dates`, `LEVEL_MODEL` and `SEASONS`. These are copies of the BPM and PIPM helpers. The BPM and PIPM originals are untouched, so their own freeze hashes still hold.
- `src/bil/models/xpm/validation.py` no longer imports `bil.models.bpm` or `bil.models.pipm`:
  - Its own `native_adapter` takes a `cold` split.
  - The BPM comparators (`bpm_bpm2`, `pipm_classic`) use `BPM_COLD = (-1.7, -0.3)`, and a test pins it to `bpm.validation.COLD`.
  - The closure drops from 68 to 61 files, with no `bpm/` or `pipm/` paths.
- `tests/test_xpm_validation.py`:
  - `xpm-freeze-v1` is now verified as historical: every hashed path must match its blob at freeze commit `f6aae53`. This is the same approach as PR #423's `da8242d`.
  - New tests check that the closure contains no `bpm`, `pipm` or `pulse` path, and that the neutral helpers match the BPM and PIPM copies.

## Decisions

- **Copy, don't move.** Rewiring `bpm.validation` or `pipm.validation` to call the neutral module would change their hashes and break `bpm-freeze-v1` and the PIPM freeze.
- **v1 is now historical.** `check_freeze` still compares against HEAD, so it now refuses to rescore v1. That is the intended strict behaviour. #428 writes `xpm-freeze-v2` with the new closure.
- **Overlap with PR #423 (still open).** Both edit the same test the same way. Whichever merges second has a trivial conflict.

## Verification

- `uv run pytest tests/test_xpm_validation.py`: 19 passed.
- I appended a comment line to `bpm/rating.py` and `pipm/validation.py` and re-ran the tests: they passed. I then reverted the edit.
- Full suite: 1419 passed, 3 skipped. ruff, ruff format --check and mypy are clean.

## Next

#425, #426 and #427 (bug fixes), then #428 (freeze v2 and scoring).
