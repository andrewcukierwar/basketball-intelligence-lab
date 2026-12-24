# Agent run: finished seasons on the site

- **Date:** 2026-12-24
- **Status:** Built and tested, and on the local site.
- **Related issues:** #926, #921
- **Branch:** `claude/issue-926-past-seasons`

## Work completed

- `bil.site.seasons` writes pages for 2016-17 to 2025-26 to `<live output>/seasons/` (50 MB, 15 seconds). The API serves them with `?season=2025`.
- A season picker on every page but the styles map, which has its own. Players, profiles, teams, movers, fantasy and the Track Record (from 2018-19) have past seasons; Explore has one table, `past_seasons`. The other pages say that they have none.
- `bil.site.publish` packs the seasons too. Nothing was published.

## Key decisions

- A season is ranked by the rating of its last morning. WAR uses that rating and the possessions really played.
- The pages live outside the nightly editions, because they never change.
- 2024-25 has five neutral games without a home team in the logs. They count in the standings and have no forecast.

## Verification performed

| Check | Actual result |
| --- | --- |
| Records, ratings and forecasts of all ten seasons read by eye | Plausible: 2016-17 Curry first and Warriors 67-15; 2025-26 Jokić first and Thunder 64-18 |
| Every past page at 1536 and 390 pixels | No overflow, no script errors |
| New tests: `tests/test_seasons.py`, `web/seasons.spec.js`, web API, packing | Pass |

## Next actions

1. Make the pages again when the shown scale changes, and once a year when a season ends.

Independent review found two bugs, both fixed and tested: Explore ignored the chosen season, and names in `past_seasons` opened this season's profile. After the fixes 94 of 94 page tests and the full package suite passed.
