# 2026-12-22: BILL local site on real data (#873)

**Status:** Complete. **Issue:** [#873](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/873). **PR:** #875.
**Branch:** `feature/bill-873`. An earlier agent built the first preview on invented data. This run finished the issue.

## Objective

A local website on #865's exports: linked player chart, card and table, and a Track Record scored without lookahead.

## Work completed

- `src/bil/site/`: checks an export and its run, and writes the site's JSON. `web/`: read-only API and pages.
- Player page, player profiles, Track Record with two baselines, freshness notices, and a footer with sources and version.
- A CI job for the API and the pages at 390 and 1280 pixels.
- [Guide](../site.md), ADR-0103.

## Key decisions and discoveries

- **Impact is the JALEN rating, not #794's hindsight value.** Chart and table therefore compare like with like: the same estimate before opening night and today.
- **None of the 433 scored forecasts was saved before tip-off,** because no live job is installed. The page says so first.
- The page's JALEN scores (RMSE 13.949, log loss 0.6139) equal #864's record, which other code computed.
- 72 rated players have no projection, among them stars who missed last season, such as Tyrese Haliburton. #797 can add one.

## Verification performed

| Check | Actual result |
| --- | --- |
| `tests/test_site.py` | 16 passed |
| Web API tests, strict mypy, Prettier | Passed |
| Browser tests at 390 and 1280 pixels | 6 passed |
| Real pages, December 22 export | Players, a profile and Track Record looked at in both sizes |
| Full suite, lint, types | CI |
| Independent review | Astra 6.3, medium effort: four findings and three suggestions, all fixed, then approved |

## Blockers and remaining risks

- The site is rebuilt by hand after each nightly run until the live job is installed.
- Two finished games have no forecast: a source gap (IND at DEN, November 7) and the NBA Cup final, which is not a regular-season game.

## Next actions

- #797 fills in the profiles; #798 the Forecasts page.
