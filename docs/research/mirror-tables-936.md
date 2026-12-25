# What the GitHub mirrors add (#936, #946)

**Date** 2026-12-24 · **Evidence class** Documented (counts), Original (checks), Experimental (the test) · No NBA host was contacted.

`sportsdataverse/hoopR-nba-stats-raw` was read at commit `0e62f44f`.

| Source | Seasons with data | Verdict |
| --- | --- | --- |
| `gamerotation` | 1995-96 on; every game only from 2015-16 | Used to check lineups in [the possession recovery](possession-recovery-m15.md) |
| `boxscoredefensivev2` | **2017-18** on. Older files are empty | Adds nothing to `matchups-v2-reviewed` |
| `boxscoreplayertrackv3`, 2026-27 | 435 of 452 games to December 23 | Usable. 15 of the 17 gaps are the last night |
| `nba_stats_game_report_shots` | 2026-27 only | Usable, for about 94% of shots |
| Season dashboards, one commit a day | Dated since September 30, 2026 | **New:** gives hustle for single games |
| Season hustle and shot dashboards | 2015-16 on, 2013-14 on | Usable as earlier-season totals |

## Defensive box scores are the matchups added up

Over 245,000 player-games from 2017-18 to 2025-26, partial possessions agree in at least 99.9%, and shots and turnovers in at least 99.9% too.
The issue expected 2016-17 as well, but those 1,414 files list no players. For 2026-27 only 90 of 452 files are filled, and the first three
give one player over 2,000 minutes. `stats_mirror` marks such games `plausible = false`.

**Live path:** the release `nba_stats_game_matchups`, which the nightly build already reads. On December 23 it lacked 388 player-games, 343 of
them only late.

## Assignment difficulty does not help v10

JALEN v4's Idea 7, tested on held-out games under [a protocol written first](assignment-difficulty-936-protocol.md). RMSE change of v10's
30-minute margins, with 95% intervals:

| Term | 2019-20 to 2024-25 | 2025-26, held out | Points per standard deviation, all seasons |
| --- | --- | --- | --- |
| Rating of the scorers guarded (primary) | +0.003 [−0.002, +0.009] | 0.000 [−0.002, +0.002] | 0.04 ± 0.14 |
| Usage of the scorers guarded | +0.001 [−0.002, +0.004] | −0.004 [−0.010, +0.001] | 0.18 ± 0.14 |
| Both | +0.005 [−0.001, +0.012] | −0.005 [−0.010, +0.001] | −0.04 ± 0.15, 0.19 ± 0.15 |

**Not adopted.** The earlier gain was measured on JALEN's own ratings and on the seasons that chose it. A small gain cannot be ruled out.

## Hustle and tracking for single games, from dated dashboards

The NBA publishes hustle per game only on hosts that agents may not contact. The mirror commits the season-to-date dashboards every morning, so the
difference between two mornings is one game. `dashboard_history` keeps it only if the player had exactly one game between them and the minutes
agree with the box score.

| Dashboard | Player-games of 9,955 | Shown | Check against the NBA's per-game file |
| --- | ---: | --- | --- |
| Hustle | 9,326 (94%) | The next morning | None exists. 109 rows (1.2%) hold a value below zero |
| Catch-and-shoot, pull-up | 9,911 | The next morning | Not checked |
| Passing | 7,276 | A day later | Passes equal in 99.0% |
| Possessions (touches) | 7,276 | A day later | Touches equal in 99.0% |
| Rim defense | 7,167 | A day later | Shots defended equal in 98.6% |
| Drives, elbow, paint and post touches, speed, efficiency | 7,276 | A day later | Not checked |
| Rebounding | 6,427 | A day later | Not checked |

- **Corrections.** The NBA revises old games. A change on a day without a new game is dropped. Adding it to the latest game was tried and was
  worse: passes agreed in 97.4% and negative hustle rows rose to 190.
- **Before 2026-27** the history holds only finished seasons, so this route gives nothing for 2016-17 to 2025-26.

## The shot report

71,036 shots of 433 regular-season games. Every shot has a closest defender, contest distance, shot clock and the NBA's expected FG%.

- It holds 94% of attempts. The missing ones are not the blocked ones.
- On the second half of these games, location alone has a Brier score of 0.2331, location with defender distance 0.2282, and the NBA's expected FG%
  0.2168. On threes that expectation is close for makes and misses (0.379 and 0.368), which gives no sign that it has seen the result. How the NBA
  computes it is not published.
- The file is replaced every day, so past versions are lost unless copied. It is now on the weekly capture list. That starts only when the live
  capture's code is updated, which needs the maintainer's approval.

## The weekly LeagueDash captures of #483: keep

- **Purpose:** they are the second copy of the season dashboards. The mirror's git history now does the daily work, but one push that rewrites
  that history would remove it.
- **Cost:** 22 MB for ten captures.
- **Stop** when a full season of `dashboard_history` has been built and stored locally. Decide after 2026-27.
- **No model test on 2026-27.** That season is the confirmatory holdout.

## Reproduce

```sh
python -m bil.data.stats_mirror fetch CLONE boxscoredefensivev2 boxscoreplayertrackv3/2027 leaguehustlestatsplayer leaguedashplayerptshot
python -m bil.data.stats_mirror build CLONE defense OUT --seasons 2018 2019 2020 2021 2022 2023 2024 2025 2026 2027
python -m bil.data.dashboard_history fetch HISTORY --since 2026-09-29
python -m bil.data.dashboard_history build HISTORY OUT --season 2027 --logs player_logs.parquet
```

Outputs: `data/raw/stats-mirror-936-v3`, `data/raw/shot-report-936-2026-12-24` and `data/processed/dashboards-2027-v1`.
