# Agent run: a Sleeper page

- **Date:** 2026-12-24
- **Status:** Built and tested, and on the local site.
- **Related issues:** #927
- **Branch:** `claude/issue-927-sleeper`

## Work completed

- `/research/sleeper`: lock-or-wait advice, a better starter from the bench, and pickups with the player to drop.
- `web/sleeper.py` reads Sleeper; `bil.site.lockin` does the arithmetic; `bil.evaluation.lock_in` fitted and tested it on past seasons.
- Site schema 1.14: `schedule.json` with tip-off times, and offensive rebounds in the fantasy rates.

## Key decisions

- ADR-0122. The league and user name are in the live folder's `sleeper.json`, because this repository is public.
- Taken from the maintainer's Sleeper project: the lock rules, the member query for locks, and the slot assignment. Not taken: other sites' projections and injury reports.

## Verification performed

| Check | Actual result |
| --- | --- |
| Backtest on 8,580 held-out player weeks | 33.29 points with the rule, 33.14 simple, 25.20 never locking |
| The maintainer's league, week 10 | Locked players, scores and tags match Sleeper's answers |
| Hand calculations, lineup against every order, key sent only to Sleeper | Pass |
| Page at 1536 and 390 pixels | No overflow, no script errors |

## Remaining uncertainty

- Pickups have no backtest. The day-to-day chance of 50% is a guess.
- No real week has yet passed with the page in use, including a game in progress.

## Next actions

1. Update the pinned nightly runner, when the maintainer agrees: its editions have an older schema than the server reads.

Independent review found eight points. Fixed and tested: postponed games, players ruled out or returning during a live game, trades within a week, too few free agents per position, cut-off answers, and redirects that could have copied the key. Open: the nightly runner's older schema, which only the maintainer updates. A front-page hover test that failed about one time in six was made to point again after the page settles.
