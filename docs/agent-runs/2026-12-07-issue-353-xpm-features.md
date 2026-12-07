# Agent run: xPM features, decayed RAPM and rolling layers (#353)

- **Date:** 2026-12-07
- **Status:** Awaiting review
- **Related issues:** #353 (parent #350), #351, #352, #413 (draft-slot source, resolved by PR #416)
- **Branch / commit / PR:** `claude/issue-353-xpm-features`, no PR (not authorized). Build code commit `31ea15e`.

## Objective and authorized scope

Implement the xPM box and demographic prior with dated parents, the time-decayed game-state ridge RAPM with per-season-month intercepts, and the daily 90-day box and 60-day plus-minus layers, with leakage tests, builds and documentation. No push, PR or merge.

## Work completed

- `src/bil/models/xpm/rapm.py`, `features.py`, `rolling.py`; `tests/test_xpm_rapm.py`, `tests/test_xpm_features.py`; `docs/research/xpm-features.md` and `xpm-features-v1.json`; spec §3.3 and §3.4 amended.
- Review fixes: B1 (development blocks scored the next season too; selection rerun), bubble cell order and `season_of`, raising fallbacks, dated season-ahead rows (`after_opener`, `prior_as_of`), roster-date restriction, extra tests.
- Draft slot wired through #413's reader (merged main, no rebase).
- Builds (private): `xpm-rapm-v2`, `xpm-prior-v3`, `xpm-rolling-v2`. v1 and prior-v2 are superseded and untouched.

## Key decisions and discoveries

- v2 selection: h = 730 days, lambda_O = 2,000, lambda_D = 1,000 (v1 had 2,000 / 2,000, biased by the scoring bug). Box ridge alpha 1 (offense) and 100 (defense).
- Falsification with draft slot still triggered: no total interval excludes zero; rookie offense is significantly worse with demographics.
- No compute fallback needed (about 25 minutes per RAPM arm, 8,852 s total).

## Verification performed

See the final report for the outputs of `pytest`, `ruff check`, `ruff format --check` and `mypy src`. No independent re-review of the v2 changes has run.

## Blockers and remaining risks

- `gt-weight` and `foul-wide` arms not built.
- Sparse-month intercepts are noisy; the half-life sits at the top of a flat grid.

## Next actions

Re-review the fixes; #354 reads `xpm-prior-v3`, `xpm-rapm-v2`, `xpm-rolling-v2` and must filter season-ahead rows by `as_of_day <= d`.
