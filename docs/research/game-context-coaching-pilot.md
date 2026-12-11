# Dated coaching appointment pilot (#524)

The pilot covers **10,316 of 56,684 historical regular-season and playoff
team-games (18.2%)** from 2004–05 through 2025–26. It also covers 117 of
684 such team-games in the pinned 2026–27 schedule through December 8.
Those recent games use retrospective source research. They have no
prospective capture receipt.

## Evidence and coverage

The [appointment ledger](game-context-coach-appointments.json) contains 39
bounded, dated appointments. Each record cites the appointment and its
replacement or the last date its continuation could be supported. An
explicit coverage bound ends the evidence, without asserting that the
coach stepped down on that date. The context manifest pins the exact
appointment bytes. A separate audit joins each team, coach name and
numeric NBA coach ID to a SHA-256-verified annual SportsDataverse file.
Season rows supply identity only. They can omit incumbents, leave out
acting coaches or contain the next staff snapshot. [Mirror release](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_coaches)

A row is eligible when the game date falls inside the half-open effective
interval and the appointment was known before that date. Validated
intervals must be disjoint for each team. Tenure continues when an interim
appointment becomes permanent without a change of coach. Source-cited
exception dates suppress the appointment value. These are known holes in
a partial audit. Other temporary absences may still need corroboration.

The scope is the announced appointment. A verified game-night
assignment requires separate game-level corroboration. Two examples show
why a same-day appointment prevents 100% assignment under the current
strict date rule. Milwaukee's January 22, 2018 game and San Antonio's
November 2, 2024 game both remain null. Mitch Johnson becomes eligible
at the November 4 Spurs game. The archives inspected did not provide a
complete pre-tip game-by-game witness. [Milwaukee announcement](https://toronto.citynews.ca/2018/01/22/milwaukee-bucks-fire-coach-jason-kidd-name-prunty-as-interim-head-coach/)
[San Antonio announcement](https://www.espn.com/nba/story/_/id/42155705/spurs-gregg-popovich-misses-game-vs-wolves-due-illness)

The rebuilt pilot has 65,064 rows. Its ordered column names and types are
identical to the venue-only v3 release. A bidirectional multiset
comparison found zero changes outside the coach columns. This diagnostic
is opt-in via `--coaches`.

Coverage varies with documented appointments. The validation JSON records
the counts for every season. The last four complete seasons and the partial
2026–27 season illustrate that variation.

| Season | Team-games with an appointment | Eligible team-games |
| --- | ---: | ---: |
| 2022–23 | 723 | 2,628 |
| 2023–24 | 507 | 2,624 |
| 2024–25 | 414 | 2,628 |
| 2025–26 | 529 | 2,630 |
| 2026–27 through December 8 | 117 | 684 |

## Exploratory pre-2023 replay

The replay uses only games with appointment evidence for both teams and
observed pregame win percentages. Each of the four test seasons trains
on earlier seasons. The base uses signed back-to-back and win-percentage
differences. The added terms use tenure, interim status, the offseason
appointment flag and the first 30 days for midseason appointments.
Feature variation is checked on training data. Both models score the same
407 games, with whole-game bootstrap intervals.

| Outcome | Change from base | Game-clustered 95% interval |
| --- | ---: | ---: |
| Margin RMSE (points) | +0.061 | [−0.074, +0.211] |
| Home-win log loss | +0.00303 | [−0.00568, +0.01228] |

Pinned team-box metrics support two ten-game windows on each side of a
midseason coaching change. Coverage and complete windows restrict both
cases to Minnesota. The comparisons are descriptive and can reflect
roster, schedule and era changes.

| Change | Pace difference [95% CI] | 3PA share difference, percentage points [95% CI] |
| --- | --- | --- |
| Thibodeau to Saunders, January 2019 | +2.07 [−0.42, +4.59] | +2.71 [−2.16, +7.93] |
| Saunders to Finch, February 2021 | +4.84 [+1.56, +8.25] | −1.43 [−6.25, +4.01] |

Both prediction intervals include zero. Full coaching
coverage, day-of evidence under an approved timestamp contract, and
prospective appointments still need independent sources.

## Reproduction

Save the SportsDataverse GitHub API release inventory for
`nba_stats_coaches` locally. The backfill checks the publisher's digest
and size before accepting each Parquet. Keep raw identity files private.

```sh
python -m bil.data.m12_backfill nba_stats_coaches <saved-release-inventory.json> data/raw/m12-coach-identity
coaches=docs/research/game-context-coach-appointments.json
out=data/processed/game-context-v3-coach-rebuild
python -m bil.data.game_context --coordinates data/raw/m12-sdv/arena-coordinates.csv --coaches "$coaches" --output "$out"
python scripts/game_context_coach_validate.py --ledger "$out" --coaches "$coaches" --coach-identity data/raw/m12-coach-identity --output /tmp/game-context-coaches.json
```
