# Agent run: xPM features, decayed RAPM and rolling layers (#353)

- **Date:** 2026-12-07
- **Status:** Awaiting review
- **Related issues:** #353 (parent #350), #351, #352
- **Branch / commit / PR:** `claude/issue-353-xpm-features`, no PR (not authorized)

## Objective and authorized scope

Implement the xPM box and demographic prior with dated parents, the time-decayed game-state ridge RAPM with per-season-month intercepts, and the daily 90-day box and 60-day plus-minus layers, with leakage tests, builds and documentation. No push, PR or merge.

## Work completed

- `src/bil/models/xpm/rapm.py`: decayed ridge RAPM on #352's targets (month and playoff cells, forecast-intercept rule, #26 coordinate search, weekly cutoffs, M60).
- `src/bil/models/xpm/features.py`: 20 padded box rates, demographics from `RookieAttributes`, dated `prior-ahead` and `box-now` mappings, box-only variant, alpha selection, the falsification, season-ahead P, B90.
- `src/bil/models/xpm/rolling.py`: daily and weekly rolling builds.
- `tests/test_xpm_rapm.py`, `tests/test_xpm_features.py`; `docs/research/xpm-features.md` and `xpm-features-v1.json`; spec §3.3 amended (intercept notation, forecast rule, playoffs).
- Builds (private): `xpm-rapm-v1`, `xpm-prior-v1`, `xpm-rolling-v1`. Commands are in `docs/research/xpm-features.md`.

## Key decisions and discoveries

- Selected h = 730 days, lambda_O = lambda_D = 2,000 (flat surface), alpha = 1 for all four box ridges.
- Falsification triggered: the demographic prior does not reliably beat box-only on total MSE for rookies or low experience; defense gains are significant, rookie offense is worse. Draft slot is absent because the bios file is not on this machine, so the test covers age, height and experience only.
- No compute fallback was needed (about 22 minutes per RAPM arm).
- `fit_joint` handles the month intercepts as dummy columns with no change to `bil.models.rapm`.

## Verification performed

See the final report for exact outputs of `pytest`, `ruff check`, `ruff format --check` and `mypy src`. No independent review has run.

## Blockers and remaining risks

- Draft slot missing (bios file). Supply it and rerun `features` and `rolling` to activate the draft terms.
- `gt-weight` and `foul-wide` arms not built.
- Independent review of the RAPM and leakage logic is still needed before merge.

## Next actions

Independent review; if the bios become available, rebuild the prior; then #354 (stack) can read `xpm-prior-v1`, `xpm-rapm-v1` and `xpm-rolling-v1`.
