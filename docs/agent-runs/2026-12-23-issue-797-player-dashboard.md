# Agent run: player profiles and team pages

- **Date:** 2026-12-23
- **Status:** Completed; the PR records CI and review
- **Related issues:** #797 (tracker #763), builds on #873
- **Branch / commit / PR:** `claude/issue-797-player-dashboard`

## Objective and authorized scope

The maintainer asked for #797 to #804 in order on the local site, with real model data, and without #874 (Render). #797 asks for
player profiles that explain the rating, comparisons, types, matchups, #794's hindsight in its own clearly separate place, and team
pages with lineups and rotation.

## Work completed

- `bil.live.explain` splits each day's rating into skills. `bil.live.resume` also remembers a newcomer's rating from before the first game.
- `bil.live.postgame_step` gained `attribution`: points and win-probability credit for each player in each usable finished game.
- `bil.site` gained a library of past player-seasons, profiles and team pages. `docs/site.md` describes every number; ADR-0104 gives the choices.

## Key decisions and discoveries

- The box prior is made of trees, so its split into skills is a fitted approximation (97% of the offense prior's variance, 94% of defense).
  The page says so. The on-court part is exact.
- Play types come from last season. The source has no dated files for the current one.
- Independent review found that a newcomer's "first" game could be the first with play-by-play and not the first played. Those players
  (9 of 72 on December 22) now have no projection.

## Verification performed

| Check | Actual result |
| --- | --- |
| Real December 22 build, pages viewed at 390 and 1280 pixels | Pass |
| Ratings from scratch against continued ones | Largest difference 1.5e-14 |
| Attribution on the real season | 373 of 433 finished games usable; 1.24 points a game go to no player (#794's limit was 1); largest shot-calibration gap 0.076 (its limit was 0.05, on five full seasons) |
| `tests/test_site.py`, `tests/test_postgame_step.py`, `tests/test_m12_actual.py` | Pass |
| Ruff, strict mypy, Prettier, Playwright | Pass |
| Full pytest suite | CI only |
| Astra 6.3 review, medium effort | Four blockers found and fixed; see the PR for the last verdict |

## Blockers and remaining risks

- This season's attribution misses two of #794's own limits (table above). It is hindsight on a third of a season and feeds nothing.
- The live nightly job is not installed; that needs the maintainer.

## Next actions

#798 adds the forecast pages and the what-if tool.
