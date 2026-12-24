# Agent run: rank players by impact per game

- **Date:** 2026-12-24
- **Status:** Completed
- **Related issues:** #948; follows #921; opened #949
- **Branch:** `claude/issue-948-per-game`

## Objective and authorized scope

The maintainer approved points per game as the players page's default ranking, an issue about part-time scorers, and a look at how other metrics present impact.

## Work completed

- `web/players.jsx`, `web/numbers.js`: offense, defense and impact per game, a "Per 100" column, a control to switch, a tile on profiles, notes.
- `docs/research/impact-units-948.md`: the other metrics. ADR-0123, site guide, `web/llms.md`.
- #949: JALEN may overrate highly rated part-time scorers. Not started.

## Key decisions and discoveries

- Computed in the browser with one pace for everyone, so there is no schema change and the nightly job needs no update.
- The chart, headline, projection and change stay per 100.
- All sites that state a unit offer per 100 and none was seen leading with per game. The maintainer should know the default is unusual.

## Verification performed

| Check | Actual result |
| --- | --- |
| Page tests, web Python tests, package suite, linters | See the pull request |
| Screenshots at 1536 and 390 pixels, real data | No overflow, no page errors |

## Blockers and remaining risks

- Review found that text copied for AI still called every number per 100. Fixed, with a test.
- LEBRON's site refused the fetch; its unit is from search results only.
