# Forecasts during a game (#803)

**Experimental**, `retrospective_exposed`: earlier work used the past seasons, and the replays of this season were made after the games. No market input.

## Question

#796 chose a model of the win chance, final margin and total during a game: the forecast from before the game, score, clock, who has the ball and the bonus. It was tested on
a table of past possessions. Does it still work when the state is read event by event, as a live feed sends it? What do late and corrected lines cost?

## Method

- `bil.site.inplay` holds the state and the forecast in plain Python. A replay, the live reader and the web server run the same file, and a test compares it with #796's own columns.
- `bil.evaluation.m13_inplay` fits #796's selected `possession` arm on all seasons before the one it scores. The served fit (`inplay.json`) uses 2020-21 to 2025-26, so all of 2026-27 is new to it.
- The rival, also from #796, knows only score and clock.
- A score that one basket cannot explain waits until the next one agrees.

Log loss, lower is better. Ranges are 95% intervals from resampling weeks.

## Results

| Seasons | States | Served | Score and clock only | Change |
| --- | --- | --- | --- | --- |
| 2022-23 | 57,992 | 0.4812 | 0.5075 | −0.026 [−0.038, −0.014] |
| 2023-24 to 2025-26 | 174,439 | 0.4394 | 0.4904 | −0.051 [−0.059, −0.043] |
| 2026-27 to December 21, 433 games read event by event | 20,784 | 0.4663 | 0.5088 | −0.043 [−0.062, −0.020] |

By part of the game:

| Part | 2023-24 to 2025-26 | Rival | 2026-27 | Rival | Brier, 2026-27 |
| --- | --- | --- | --- | --- | --- |
| First quarter | 0.566 | 0.661 | 0.602 | 0.674 | 0.209 |
| Second quarter | 0.508 | 0.572 | 0.543 | 0.599 | 0.185 |
| Third quarter | 0.418 | 0.452 | 0.438 | 0.463 | 0.146 |
| Fourth quarter | 0.266 | 0.277 | 0.253 | 0.265 | 0.082 |
| Last two minutes | 0.153 | 0.157 | 0.141 | 0.149 | 0.044 |
| Within 5 points, last five minutes or overtime | 0.500 | 0.515 | 0.460 | 0.484 | 0.151 |
| Overtime | 0.471 | 0.483 | 0.459 | 0.517 | 0.155 |

- The forecast from before the game matters most early. By the last two minutes, score and clock say nearly everything.
- **This season home teams won less often than forecast** when BILL gave them 60% to 80%: 58% of the time at 65%, and 69% at 75%. The page shows the current table.
- The 80% ranges held 78% to 80% of final margins. In close finishes it was 75%, because a game may go to overtime. The total's ranges are too wide late: 87% in fourth quarters.
- The state knew who had the ball after 99% of events and was right in 96%. Most of the rest are fouls on a made shot, where the next free throw belongs to the shooter.

### Before the game

| | 2022-23 to 2025-26, by season | 2026-27 |
| --- | --- | --- |
| First-quarter margin, in the 80% range | 79%, 79%, 79%, 80% | 78% |
| First-quarter points, in the 80% range | 83%, 80%, 81%, 81% | 81% |
| First-half margin, in the 80% range | 79%, 78%, 81%, 79% | 80% |
| First-half points, in the 80% range | 82%, 81%, 82%, 80% | 80% |
| Chance of a close finish, log loss, and with one number for all games | 0.688 / 0.693, 0.684 / 0.689, 0.675 / 0.688, 0.671 / 0.686 | 0.693 / 0.692 |
| Winner of a close finish, and with one number for all games | 0.671 / 0.691, 0.673 / 0.693, 0.657 / 0.692, 0.673 / 0.689 | 0.669 / 0.687 |

First-quarter margins are nearly unpredictable: the typical miss is 8.2 to 8.8 points, and the results themselves spread by 8.6 to 9.0. The chance of a close finish beat one number for all games in four seasons,
by little, and not this season. #796 found no gain from expected starters, stints or the ten players on the floor, so none are used.

### The live format

`bil.live.feed` reads the league's own live files. All 1,230 regular-season games of 2025-26 from an archive we already hold were read:

- none was refused. The last scores match the archive in every game, and #796's table in 1,215 of the 1,216 games it has.
- Half of the lines were last changed within 6 seconds of the play, three quarters within 22 seconds, and 5% after about 7 minutes or more.
- To see what this costs, every fourth game was read once a minute. In the bad case, no line was there until its last correction. Then log loss was 0.4025 instead of 0.4001,
  half of the win chances did not change, and 1% moved by 13 points or more. A real feed is between the two, except that it can also show wrong lines, which the archive does not keep.

Updating a game takes under a millisecond, so the delay is that of the feed.

## Live use

`python -m bil.live.watch --live DIR --feed FOLDER` reads files that something else saves. [The site guide](../site.md) describes it. It logs each forecast with the time of the play, of the file and of the
forecast, and `--score` measures log loss, Brier score by part of the game, and delays.

**No live feed is connected.** Agents may not collect from NBA hosts, and running a collector is the maintainer's decision (ADR-0051). So there are no live delays to report yet and no forecasts saved during a game. Both are needed before any public release.

## Limits

- The check on this season uses events after the league's corrections.
- States within a game are alike, so the number of states overstates the evidence. The intervals resample weeks.
- Injuries and foul trouble during a game are not seen.

## Reproduce

```sh
uv run python -m bil.evaluation.m13_inplay --states STATES --night NIGHT --feed CSV --output NEW_DIR
```

`STATES` is #796's table, `NIGHT` a finished nightly folder, `CSV` the archived 2025-26 live files. It takes about a minute.
