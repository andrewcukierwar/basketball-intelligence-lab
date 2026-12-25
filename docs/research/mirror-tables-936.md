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
difference between two mornings is one game. `dashboard_history` finds which one from the difference itself: among a player's games of the last
four days without a row, exactly one must have the same minutes and, for tracking, the same points, assists and other box score counts.

| Dashboard | Player-games of 9,955 | Rows with a value below zero | Check against the NBA's per-game file |
| --- | ---: | ---: | --- |
| Hustle | 9,320 (94%) | 275 (3.0%) | None exists. Placed by minutes alone |
| Possessions (touches) | 9,097 (91%) | 163 (1.8%) | Touches equal in 99.1% |
| Passing | 9,097 | 4 | Passes equal in 99.2% |
| Speed and distance | 9,097 | 4 | Miles within 0.15 in 99.6% |
| Drives | 9,097 | 120 (1.3%) | Not checked. 44 rows have more drive points than points |
| Elbow, post and paint touches | 9,097 | 0, 6, 11 | Not checked |
| Rim defense | 9,014 | 26 (0.3%) | Shots defended equal in 98.9% |
| Rebounding | 8,016 | 33 (0.4%) | Rebound chances equal in 98.3% |

- **Delay.** Hustle appears the next morning in 99% of rows. Tracking mostly appears a day later, but not always, so no fixed delay is assumed. Rows use earlier
  snapshots only, and later ones never change them.
- **Corrections.** The NBA revises old games. A change without a new game is dropped. One that arrives with a new game stays inside it, which is
  where the values below zero come from. Adding dropped changes to the latest game was tried and was worse: passes agreed in 97.4% instead of
  99.0% of the rows of that version.
- **Rates** such as points per touch are not differenced. Compute them from the counts.
- **Totals only:** the shot, catch-and-shoot and pull-up dashboards. Their game counts move before their shots do, so their differences are wrong.
- **Before 2026-27** the history holds only finished seasons, so this route gives nothing for 2016-17 to 2025-26.

In the per-game tracking table, `filled` describes a whole game. A few players in filled games still have touches but no distance, so check a
player's own distance before using it.

## The shot report

71,036 shots of 433 regular-season games. Every shot has a closest defender, contest distance, shot clock and the NBA's expected FG%.

- It holds 94% of attempts. The missing ones are not the blocked ones.
- **A look at what the fields are worth** (exploratory, 2026-27, not for choosing anything). Two logistic regressions were fitted on shots before
  November 20 and scored on the later ones. Brier scores: 0.2323 with distance, distance squared, three-pointer and their product; 0.2270 with
  defender distance and its square as well; 0.2159 for the NBA's expected FG%, unfitted.
- On threes that expectation is close for makes and misses (0.379 and 0.368), which gives no sign that it has seen the result. How the NBA computes
  it is not published.
- The file is replaced every day, so past versions are lost unless copied. It is now on the weekly capture list. That starts only when the live
  capture's code is updated, which needs the maintainer's approval.

## The weekly LeagueDash captures of #483: keep

- **Purpose:** they are the second copy of the season dashboards. The mirror's git history now does the daily work, but one push that rewrites
  that history would remove it.
- **Cost:** 22 MB for ten captures.
- **Stop** when a full season of `dashboard_history` has been built and stored locally. Decide after 2026-27.
- **No model is chosen on 2026-27.** That season is the confirmatory holdout.

## Reproduce

```sh
python -m bil.data.stats_mirror fetch CLONE boxscoredefensivev2 boxscoreplayertrackv3/2027 leaguehustlestatsplayer leaguedashplayerptshot
python -m bil.data.stats_mirror build CLONE defense OUT --seasons 2018 2019 2020 2021 2022 2023 2024 2025 2026 2027
python -m bil.data.dashboard_history fetch HISTORY --since 2026-09-29
python -m bil.data.dashboard_history build HISTORY OUT --season 2027 --logs player_logs.parquet
```

Outputs: `data/raw/stats-mirror-936-v3`, `data/raw/shot-report-936-2026-12-24` and `data/processed/dashboards-2027-v2`.
