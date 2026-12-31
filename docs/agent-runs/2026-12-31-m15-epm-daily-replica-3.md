# Agent run: the daily EPM replica, third version

- **Date:** 2026-12-31
- **Status:** Completed; #1047 stays open
- **Related issues:** #1047
- **Branch:** `claude/issue-1047-closer-2`

## Objective and authorized scope

The maintainer asked to keep closing the gap to the EPM exports, bring in play-in games and cup finals, and use the exports being added overnight. ADR-0149 applies, amended for the new seasons.

## Work completed

- `scripts/m15_epm_daily_extra.py` (new): possessions of missing games, and games whose lineups miss the official plus-minus, from SportsDataverse play-by-play.
- `scripts/m15_epm_daily.py`: 2017–18 and 2018–19 teach; small weights per season; changes teach; players off all rosters stand still; one solve for team strength; the level of a season not yet seen.
- [Report](../research/m15-epm-daily-replica.md), ADR-0149 and data sources updated.

## Result

2026–27: total r 0.994 (0.993 before), SD 0.34 (0.36), changes from one listing to the next 0.91 (0.85). 89% of regulars within half a point (90%). Not exact.

## Key decisions and discoveries

- EPM's own ratings for opponents and teammates do no better than ours, so that part is settled.
- EPM's displayed skills seem to hold games after their date. The replica does not copy this; the cost is 0.001.
- 2026–27 has been scored four times in all and chose nothing.

## Verification performed

| Check | Actual result |
| --- | --- |
| ruff, ruff format, mypy `src` | Pass |
| pytest, whole suite in four parts | 5,731 passed, 6 skipped |
| Independent review, Gemini 4 Neon (medium) | Two rounds. First: one blocker (idle teams read later games) and three smaller defects, one a real double count of 13 games; all fixed and everything rebuilt. Second: no blockers, "merge" |
| Exports rated | All 72 dates of 2026–27, to December 30 |

## Blockers and remaining risks

See "What is left" in the report. The exports of 2016–17 stop at February 16, 2017; no file has arrived since December 30, 23:58.

## Next actions

- If 2016–17 is completed, it could teach too; its distance from 2026–27 makes a large gain unlikely.
- Open lead: why the defense weights drift between seasons.
- Use in a game model still needs a decision by the maintainer (ADR-0149).
