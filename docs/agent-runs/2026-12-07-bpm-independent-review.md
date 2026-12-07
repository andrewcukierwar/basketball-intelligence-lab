# Agent run: Independent cross-model review of BPM 2.0 (#335–#338) and #403 addendum

- **Date:** 2026-12-07
- **Status:** Complete (branch committed locally, not pushed)
- **Related issues:** #335, #336, #337, #338, #339, #403, #414
- **Branch:** `antigravity/issue-414-bpm-review-addendum`

## Objective and authorized scope

Perform an independent cross-model review of Claude's BPM 2.0 specification, implementation, freeze, and validation report (PRs #406, #408, #409, #411), file follow-up issue(s) for confirmed defects, and add an unregistered post-review #403 bias/variance decomposition addendum to `docs/research/bpm-validation.md` without modifying any file in the frozen `bpm-freeze-v1.json` code or input closure.

## Work completed

- Audited `docs/research/bpm-methodology.md`, `docs/DECISIONS.md` (ADR-0055), `docs/research/bpm-rating.md`, `docs/research/bpm-validation.md`, `src/bil/models/bpm/{spec,rating,validation,report}.py`, `tests/test_bpm_*.py`, and local outputs in `data/processed/bpm-rating-v3` and `data/processed/bpm-validation-v1`.
- Filed follow-up issue **#414** (`[M10c] Fix BPM 2.0 offensive-only L-bar bias, final-day cutoff omission, and S8 formula gaps (bpm-rating-v4)`) covering:
  1. Offensive-only `LEAD_SQL` `lbar` bias (−0.50 to −0.64 league mean across 19 seasons).
  2. Missing `max(gdate) + 1 day` post-regular-season cutoff omitting the final regular-season day from playoffs, `next_season_rapm`, and as-of stability.
  3. Methodology gaps from the truncated S8 fetch (`39,939 / 56,536` chars): omitted 120% team-rating multiplier and `pts-fit` baseline `B = 1.0727` discrepancy (2016–17 LeBron `+0.51` pts/100 vs S8's `7.6`), sequenced after `#339`.
  4. Minor docstring/handoff cleanup (`validation.py:11` "same-day" vs lag-1, stale `#338` handoff statuses).
- Cross-referenced **#403** with Gold and Silver BPM `context_matched` `bias² + var_mse` decompositions, and **#339** with specific S8 arithmetic audit targets.
- Added the post-review `#403` decomposition addendum and `#414` gap pointer to `docs/research/bpm-validation.md` (strictly outside the frozen `bpm-freeze-v1.json` closure).

## Verification performed

| Check | Result |
| --- | --- |
| `uv run pytest -q tests/test_bpm_rating.py tests/test_bpm_validation.py tests/test_bpm_report.py` | 38 passed |
| `uv run ruff check` / `ruff format --check` / `mypy src/bil/models/bpm` | All passed |
| `bil.models.bpm.validation.check_freeze(...)` (live against `bpm-rating-v3`, `pipm-rating-v2`, M11 cache) | Passed (`39c5aecc2a08003d8a526bd44c439cf5287bbfb4ecf4a5111902f5e68a01e408`) |
| `bil.models.bpm.report.summarize(...) == docs/research/bpm-validation-v1.json` | Exact match (`True`) |

## Next actions

- Push `antigravity/issue-414-bpm-review-addendum` and open/merge a small docs PR if desired.
- Execute `#339` (manual arithmetic audit against Basketball-Reference) before implementing `#414` (`bpm-rating-v4` / `bpm-freeze-v2`).
- Resolve `#403` before freezing the `#348` 6-model M11 benchmark.
