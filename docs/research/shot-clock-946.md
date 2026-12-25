# The shot clock at each shot, from play-by-play (#946)

**Evidence:** Original engineering; the clock is an estimate (**Inferred**), compared with the NBA's true values for 2026-27 (**Documented**). 2026-12-25 · Code: `bil.data.shot_clock_946`

**Why.** The NBA's shooting splits by shot clock (`LeagueDashPlayerPtShot`) are in no permitted copy, and the maintainer's own capture is blocked. The licensed mirror's `leaguedashplayerptshot` files are totals without any split.
Play-by-play tells when each possession began, so the shot clock can be worked out.

**Data:** `data/processed/shot-clock-946-v1`, private. 3,000,111 field goal attempts, 2013-14 to December 23, 2026, from the mirror's `playbyplayv3` (CC-BY-4.0, commit `b45c20fc`).

- `shots.parquet`: one row per attempt with the estimated clock, what started it and the NBA's range.
- `player_season.parquet`: attempts and makes, all and threes, per player, season type and range.

## How good it is

**Attempts** are those of the mirror's box scores (`stats-mirror-936-v2/box.parquet`, from `boxscoretraditionalv3`) for every player in every game, except three players' games of 2016-17. The splits therefore add up to a player's full attempts.
Older game logs on disk differ in four more player games, which the NBA has revised since. The NBA's own dashboard misses 0.1% to 1.2% of the attempts of finished regular seasons.

**The clock**, in the odd-numbered games of 2026-27; the delays were set on the even-numbered ones. Shots are matched by the feed's own event number:

| | Shots |
| --- | --- |
| Attempts in these games | 37,841 |
| In the shot report | 35,611 |
| With a running clock (not 0, which the report says when it is off, nor 24, which it often says wrongly after an offensive rebound) | 34,146 |
| Of these, estimated as off or unknown | 205 |
| Compared | 33,941 |

- **78% of the compared shots fall in the NBA's exact range**, and also of all 34,146. Half are within one second and 90% within 2.7; the average error is 0.1 seconds.
- In the last minute of a quarter, or the last two of a game, it is 81%.
- When the estimate says the clock was off, the report agrees in 744 of 789 cases (94%).
- By absolute error, shots after offensive rebounds and made baskets are the least certain (90% within 4 and 3 seconds), and those after free throws the most certain (1.3).
- League shares are close, and players' shares correlate with the true ones (138 players with 100 shots or more):

| Range | True share | Estimated share | Correlation across players |
| --- | --- | --- | --- |
| 24-22 | 0.9% | 1.7% | 0.60 |
| 22-18 | 13.9% | 14.1% | 0.90 |
| 18-15 | 16.8% | 16.5% | 0.74 |
| 15-7 | 51.0% | 50.3% | 0.86 |
| 7-4 | 9.8% | 9.8% | 0.80 |
| 4-0 | 7.5% | 7.5% | 0.91 |

The odd-numbered games are not wholly unseen: the review found four mistakes in the rules by reading games of both kinds, and they were corrected before this table was made.

## Rules

- **Start.** The clock starts at what gave the team the ball, plus a delay: 4 seconds after a made basket or 1 where the game clock stops (last minute of quarters one to three, last two minutes of the fourth and of overtime), 3 after an offensive rebound, 2 after a defensive rebound or
  the start of a period, 1 after a turnover, free throw or foul.
- **Resets.** An offensive rebound gives 14 seconds since 2018-19 and 24 before. After a blocked shot the clock runs on, since the ball rarely touched the rim. A defensive foul or kicked ball leaves at least 14.
- **Unknown** (0.3%, and 0.4% in 2026-27): shots after a jump ball during play, or after free throws that let the team keep the ball.
- **Rebounds are counted from the miss.** Until 2025-26 the play-by-play lists a rebound two or three seconds after the miss, and this season at the same second. With delays set on this season, the first version gave earlier seasons three times too many shots in the first two seconds.
  The time from a miss to the next shot is the same from 2018-19 to 2026-27, so it is used instead.

## Limits

- **Single shots before 2026-27 cannot be checked.** The delays come from this season alone. League shares are steady from 2018-19 on, which rules out a large shift but does not prove the accuracy for a shot or a player. In 2013-14 to 2016-17 misses and rebounds
  are timed a little differently, so allow for another second there.
- The break in 2018-19 is the new rule of 14 seconds, not a fault.
- Shares of 24-22 are too noisy for single players.
- 2026-27 is used here to measure a clock, not to fit or choose a forecast.
- **Touch time** cannot be worked out this way, and dribbles and defender distance have their own tables (#673).

```sh
python -m bil.data.stats_mirror fetch CLONE playbyplayv3/2014 ... playbyplayv3/2027 --commit b45c20fc4df396cd168fcfb8cdaffebf6ebfd231
python -m bil.data.shot_clock_946 CLONE data/processed/shot-clock-946-v1 --seasons 2014 ... 2027 \
  --check data/raw/shot-report-936-2026-12-24/game_report_shots_2027.parquet
```
