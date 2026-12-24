# Agent run: show ratings 14% closer to zero

- **Date:** 2026-12-23
- **Status:** Built and tested. The live runner still has the older code.
- **Related issues:** #909, #915
- **Branch:** `claude/issue-909-rating-scale`

## Objective and authorized scope

The maintainer approved smaller displayed ratings and a try of the lineup collector on a game night.

## Work completed

- `bil.site.scale` multiplies every shown JALEN rating, range, part and the replacement level by 0.86. `move` grows in turn, so trades keep their results. Rule and evidence: ADR-0118.
- Corrected the tip-off guide: ESPN's pregame summaries, already collected every ten minutes for 72 games, never listed a starter. The NBA collector is the one to try.

## Key decisions and discoveries

- v1's scale is 0.86. The 0.79 quoted earlier was v2's.
- The scale lives in the site build and not in the exports, so seals and forecasts stay as they are.

## Verification performed

| Check | Actual result |
| --- | --- |
| Site build from the real night into a private copy, against the live edition | All 514 players at 0.86 of before to within rounding; games, props pages, season and fantasy unchanged; 8 sample trades identical |
| `ruff`, `mypy src`, `tests/test_site.py`, web API and MCP tests | Pass |
| Browser tests | Left to CI |

## Blockers and remaining risks

- The runner builds the site with its own pinned code, so the change shows only after that copy and the web server are updated together: the data schema is now 1.11.

## Next actions

1. Maintainer: approve updating the runner and the site.
2. Maintainer: run the lineup collector on a game night.
