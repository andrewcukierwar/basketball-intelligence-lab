# Agent run: fantasy projections

- **Date:** 2026-12-23
- **Status:** Completed; the PR records CI and review
- **Related issues:** #799 (tracker #763), builds on #798
- **Branch / commit / PR:** `claude/issue-799-fantasy`

## Objective and authorized scope

Daily and rest-of-season projections, nine-category values with punting, points leagues, and alerts for who gains when a player is out. Part of
the maintainer's request for #797 to #804 on the local site.

## Work completed

- `bil.evaluation.m13_outlook` backtests the method; `bil.live.outlook` runs it in a new nightly step, `outlook`.
- `bil.site.fantasy` and the page `/research/fantasy`. The Research tab is now a list of tools.
- [Results](../research/m13-outlook.md), ADR-0106 and the site guide.

## Key decisions and discoveries

- Minutes, availability and rates are separate, so the reader can see which one drives a total.
- The openings list uses the exact what-if arithmetic of #798 and not a second model. The bigger role of the players left comes from running
  #792's head again as if nobody were out; only points and assists passed on later seasons, so only those are shown.
- Independent review found four blockers: the backtest knew how many games each team would play, the seven-day view counted players listed out
  today, the bigger role was missing, and one accuracy claim was too wide. All were fixed and the backtest was rerun.

## Verification performed

| Check | Actual result |
| --- | --- |
| Walk-forward backtest, 2019-20 to 2025-26 | Better than season averages in all 20 lines and both periods |
| `outlook` step on the real December 22 data | 369 players in 20 seconds |
| Site build and page on that data at 390 and 1280 pixels | Viewed, no overflow |
| `tests/test_outlook.py`, `tests/test_site.py`, Playwright, Ruff, strict mypy | Pass |
| Full pytest suite | CI only |

## Blockers and remaining risks

- A player just ruled out for the season keeps a normal projection until games are missed.
- Projections have no range.

## Next actions

#800 adds the props page.
