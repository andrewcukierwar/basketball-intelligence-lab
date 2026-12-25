# Opening-week minutes from preseason games (#938)

**Date** 2026-12-24 · **Evidence** `retrospective_exposed`, `prospective_claim: false`, **Experimental**. [Protocol](preseason-minutes-938-protocol.md), committed
before scoring.

**Answer: yes.** With preseason box scores, misplaced minutes on opening night fall from 72–80 to 44–46 per team, and player stat lines in each team's first five
games improve by about 1%. Both tests pass, and both hold on the later seasons. After the first game the older minutes are as good or better.

## Preseason box scores

| Seasons | Games | State |
| --- | ---: | --- |
| 1996-97 to 2002-03 | 396 | Players are listed, but with no minutes or stats |
| 2003-04 | 95 | Minutes in a few games only |
| 2004-05 | 48 | Points, but about a quarter of the minutes |
| **2005-06 to 2018-19** | 1,398 | 45 played games have no box score, 43 of them before 2007-08. 27 of 2,793 team games lack minutes and are left out |
| 2019-20 | 0 | **Missing** |
| **2020-21 to 2025-26** | 402 | Every played game is there, none short of minutes |
| 2026-27 | 0 | **Missing** |

These come from `hoopR-nba-stats-raw` (CC-BY-4.0) and are in `stats-mirror-936-v2/box.parquet` with NBA player and game ids. The issue knew of 2014-15 onward.
A team game counts as short below 235 of its 240 minutes. Outside those, a few players scored but have no minutes; they are treated as absent.
For the gaps, other sources were checked:

- **Same mirror, play-by-play:** the preseason files of 1996-97 to 2005-06 hold no events.
- **SportsDataverse ESPN boxes and schedules:** no preseason game in any season.
- **`AmeyaMprojects/nba-predictor` on GitHub:** has 78 games of 2019-20 and 67 of 2026-27 with an NBA team, from the same NBA endpoint. All 1,913 of its lines for the 2022
  preseason equal the licensed copy in points and shots, and in minutes after rounding to whole ones. It has **no license**. The maintainer approved private use on
  2026-12-25 (ADR-0133), after the results below; see [2019-20](#2019-20-added-later).

## Misplaced minutes

Half the sum of absolute errors over everyone projected or playing, per team game.

| Team's game | v10 | `trees` (#835) | `plain` | `preseason` |
| --- | ---: | ---: | ---: | ---: |
| **Choosing: 2018-19, 2020-21 to 2022-23** | | | | |
| 1 | 80.3 | 80.0 | 93.1 | **45.9** |
| 2 | 31.8 | **31.1** | 32.7 | 32.1 |
| 3 | 35.3 | **35.0** | 37.2 | 36.6 |
| 4 | 32.4 | **31.8** | 33.2 | 33.0 |
| 5 | 34.0 | **33.7** | 35.2 | 35.4 |
| **Later: 2023-24 to 2025-26** | | | | |
| 1 | 72.0 | 68.9 | 86.0 | **44.4** |
| 2 | 29.5 | **28.0** | 30.4 | 29.9 |
| 3 | 29.8 | **29.1** | 31.1 | 30.7 |
| 4 | 30.2 | **29.4** | 31.7 | 31.9 |
| 5 | 30.4 | **29.9** | 32.2 | 32.6 |

`preseason` minus each reference over games 1 to 5, with 95% intervals:

| Against | Choosing (600 team games) | Later (448) |
| --- | --- | --- |
| v10 | −6.2 [−7.6, −4.7] | −4.5 [−6.0, −3.0] |
| `trees` | −5.7 [−7.1, −4.3] | −3.2 [−4.6, −1.8] |
| `plain` | −9.7 [−10.9, −8.5] | −8.4 [−9.8, −7.1] |

Every 99% interval is below zero too. `plain` is the same learner without the preseason, so the gain comes from the preseason and not from the learner. **Without a
preseason file the method is much worse than v10** (124 minutes against 79 on opening night of 2019-20), so the code refuses to run without one.

## 2019-20, added later

On 2026-12-25 the method was scored on 2019-20 with that preseason (`preseason-gap-938-v1`). Nothing was chosen or changed: the season trains no minutes arm, and the minutes
of all other seasons came out the same. The stat lines of later seasons are calibrated on earlier ones, 2019-20 included, and moved by less than 0.01 points of a percent.

| 150 team games | v10 | `trees` | `plain` | `preseason` |
| --- | ---: | ---: | ---: | ---: |
| Opening night | 79.2 | 89.6 | 120.4 | **44.1** |
| Games 1 to 5 | 40.5 | 42.1 | 49.5 | **34.2** |

`preseason` minus v10 over games 1 to 5: −6.3 [−9.1, −3.6]. This is an eighth season with the same gain. As before, the gain does not last beyond opening night. The program does
not report stat lines for this season. The 2026-27 preseason was stored and not scored.

## Player stat lines

CRPS on #792's rows for these games, given that the player appears, against #837's `played` minutes.

| | Choosing (6,003 lines) | Later (4,585) |
| --- | --- | --- |
| All eight stats | −1.4% [−1.9, −1.0] | −0.8% [−1.2, −0.4] |
| Points | −2.0% | −2.1% |
| Rebounds | −2.7% | −1.4% |
| Assists | −1.7% | −0.9% |
| Minutes, mean absolute error | 5.10 to 4.71 | 4.78 to 4.56 |

No stat got worse in either period.

## Use

- **Opening night only:** `preseason_938.opening_night` gives a team's minutes for its first game. It drops every game dated on or after the day of the forecast and
  refuses undated games, a team without a preseason game, and a team that has played already. From the second game on, use #835's minutes. This switch was
  read off the table above, not set in advance. It is supported by both periods.
- For stat lines the preseason model can serve all five games.
- **First live use is October 2027.** It needs that preseason's box scores by opening night, which the mirror did not have for 2026-27.
- Margins were not scored again: #913 found 0.000 [−0.004, +0.006].

## Limits

- Players whom v10 does not project have no stat line, so they are not in the CRPS figures.
- All seasons had been seen before in this project.
- **Corrected after the first scoring.** Review found that the preseason was read in the order of game ids instead of dates, that a traded player's last team was
  found by game number instead of date, that short box scores were used, and that 84 games had no date. The mirror's schedule file dates all of them. The table
  shows the corrected run. No figure moved by more than 0.7 minutes.
- 2019-20 trains neither new arm, because it has no preseason. The protocol did not say so.

## Reproduce

`python -m bil.data.stats_mirror fetch CLONE boxscoresummaryv2 scheduleleaguev2`, then `build CLONE game OUT` and `build CLONE schedule OUT`. Then, in about 50 seconds:

```sh
python -m bil.evaluation.preseason_938 --box stats-mirror-936-v2/box.parquet --dates OUT/game.parquet --schedule OUT/schedule.parquet \
  --kept kept-30.pkl --known 835/run2/lead-30.pkl --rows 792/rows-r2.npz --lines-run 792/run2/results.json --minutes 837/run1/minutes.npz --output NEW.json
```

`kept-30.pkl` is what `m12_absence_reasons` (#937) keeps of the v10 harness. The other files are outputs of the named issues.
