# The shot clock at each shot, from play-by-play (#946)

**Evidence:** Original engineering; the clock is an estimate (**Inferred**), compared with the NBA's true values for 2026-27 (**Documented**). 2026-12-25 · Code: `bil.data.shot_clock_946`

**Why.** The NBA's shooting splits by shot clock (`LeagueDashPlayerPtShot`) are in no permitted copy, and the maintainer's own capture is blocked. The licensed mirror's `leaguedashplayerptshot` files are totals without any split.
Play-by-play tells when each possession began, so the shot clock can be worked out.

**Data:** `data/processed/shot-clock-946-v1`, private. 3,000,111 field goal attempts, 2013-14 to December 23, 2026, from the mirror's `playbyplayv3` (CC-BY-4.0, commit `b45c20fc`).

- `shots.parquet`: one row per attempt with the estimated clock, what started it and the NBA's range.
- `player_season.parquet`: attempts and makes, all and threes, per player, season type and range.

## How good it is

**Attempts** agree with the box score for every player in every game, except three players' games of 2016-17. The splits therefore add up to a player's full attempts. The NBA's own dashboard misses 0.1% to 1.2% of them in finished regular seasons.

**The clock**, in 33,943 shots from odd-numbered games of 2026-27, which were not used to set the delays:

- 78% fall in the NBA's exact range. Half are within one second and 90% within three; the average error is −0.1 seconds.
- League shares are close, and players' shares correlate well with the true ones (138 players with 100 shots or more):

| Range | True share | Estimated share | Correlation across players |
| --- | --- | --- | --- |
| 24-22 | 0.9% | 1.6% | 0.59 |
| 22-18 | 13.9% | 13.2% | 0.91 |
| 18-15 | 16.8% | 15.4% | 0.76 |
| 15-7 | 51.1% | 52.0% | 0.87 |
| 7-4 | 9.8% | 10.0% | 0.77 |
| 4-0 | 7.5% | 7.8% | 0.89 |

- Left out of these figures: shots where the report says 0, which it does when the clock is off, and 24, which it often says after an offensive rebound, where it cannot be true.
- When the estimate says the clock was off, the report agrees in 90% of 1,651 cases.
- Clocks after free throws and turnovers are best, and after offensive rebounds worst.

## Rules

The clock starts at what gave the team the ball, plus a delay: 3 seconds after a made basket or an offensive rebound, 2 after a defensive rebound or the start of a period, 1 after a turnover, free throw or foul. An offensive rebound gives 14 seconds since 2018-19 and 24 before.
A defensive foul or kicked ball leaves at least 14. Shots after a jump ball during play, or after free throws that let the team keep the ball, are `unknown` (0.4%).

**Rebounds are counted from the miss.** Until 2025-26 the play-by-play lists a rebound two or three seconds after the miss, and this season at the same second. With delays set on this season, the first version gave earlier seasons three times too many shots in the first
two seconds. The time from a miss to the next shot is the same from 2018-19 to 2026-27, so it is used instead.

## Limits

- The delays come from 2026-27 alone. Earlier seasons can only be checked by their league shares, which are steady from 2018-19 on. In 2013-14 to 2016-17 misses and rebounds are timed a little differently, so allow for another second there.
- Shares of 24-22 are too noisy for single players.
- 2026-27 is used here to measure a clock, not to fit or choose a forecast.
- **Touch time** cannot be worked out this way, and dribbles and defender distance have their own tables (#673).

```sh
python -m bil.data.stats_mirror fetch CLONE playbyplayv3/2014 ... playbyplayv3/2027 --commit b45c20fc4df396cd168fcfb8cdaffebf6ebfd231
python -m bil.data.shot_clock_946 CLONE data/processed/shot-clock-946-v1 --seasons 2014 ... 2027 \
  --check data/raw/shot-report-936-2026-12-24/game_report_shots_2027.parquet
```
