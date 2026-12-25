# Forecasts during a game (#803)

**Experimental**, `retrospective_exposed`: earlier work used the past seasons, and the replays of this season were made after the games. No market input.

## Question

#796 chose a model of the win chance, final margin and total during a game: the forecast from before the game, score, clock, who has the ball and the bonus. It was tested on
a table of past possessions. Does it still work when the state is read event by event, as a live feed sends it? What do late and corrected lines cost?

## Method

- `bil.site.inplay` holds the state and the forecast in plain Python. A replay, the live reader and the web server run the same file, and a test compares it with #796's own columns.
- `bil.evaluation.m13_inplay` fits #796's selected `possession` arm on all seasons before the one it scores. The served fit (`inplay.json`) uses 2021-22 to 2025-26, so all of 2026-27 is new to it.
- The rival, also from #796, knows only score and clock.
- A score that one basket by the scoring team cannot explain waits until the next one agrees: a three-pointer must add three. A game ends only at 0:00 of the fourth quarter or an overtime, with a winner and a score that its plays explain.

Log loss, lower is better. Ranges are 95% intervals from resampling weeks.

## Results

| Seasons | States | Served | Score and clock only | Change |
| --- | --- | --- | --- | --- |
| 2022-23 | 57,992 | 0.4812 | 0.5075 | −0.026 [−0.038, −0.014] |
| 2023-24 to 2025-26 | 174,439 | 0.4394 | 0.4904 | −0.051 [−0.059, −0.043] |
| 2026-27 to December 21, 432 games read event by event | 20,736 | 0.4654 | 0.5080 | −0.043 [−0.062, −0.020] |

By part of the game:

| Part | 2023-24 to 2025-26 | Rival | 2026-27 | Rival | Brier, 2026-27 |
| --- | --- | --- | --- | --- | --- |
| First quarter | 0.566 | 0.661 | 0.601 | 0.674 | 0.209 |
| Second quarter | 0.508 | 0.572 | 0.543 | 0.599 | 0.185 |
| Third quarter | 0.418 | 0.452 | 0.438 | 0.463 | 0.146 |
| Fourth quarter | 0.266 | 0.277 | 0.250 | 0.261 | 0.081 |
| Last two minutes | 0.153 | 0.157 | 0.139 | 0.146 | 0.043 |
| Within 5 points, last five minutes or overtime | 0.500 | 0.514 | 0.460 | 0.483 | 0.151 |
| Overtime | 0.471 | 0.483 | 0.459 | 0.517 | 0.155 |

- The forecast from before the game matters most early. By the last two minutes, score and clock say nearly everything.
- **This season home teams won less often than forecast** when BILL gave them 60% to 80%: 59% of the time at 65%, and 69% at 75%. The page shows the current table.
- The 80% ranges held 78% to 80% of final margins. In close finishes it was 75%, because a game may go to overtime. The total's ranges are too wide late: 87% in fourth quarters.
- The state knew who had the ball after 99% of events and was right in 97%.
- One finished game is left out, because its events miss points. The page leaves it out too.

These tables take the state at fixed times, one a minute, except that close finishes and overtimes count every state. The page's own check and the watcher's `--score` take the first new state of each minute, so their numbers differ slightly.

### Before the game

"One number" is the average result of the very games being scored, so nobody could have used it. It is a hard bar.

| | 2022-23 to 2025-26, by season | 2026-27 |
| --- | --- | --- |
| First-quarter margin, in the 80% range | 79%, 79%, 79%, 80% | 78% |
| First-quarter points, in the 80% range | 83%, 80%, 80%, 81% | 81% |
| First-half margin, in the 80% range | 79%, 78%, 81%, 79% | 80% |
| First-half points, in the 80% range | 82%, 80%, 82%, 80% | 80% |
| Chance of a close finish, log loss, and with one number | 0.687 / 0.693, 0.684 / 0.689, 0.675 / 0.688, 0.671 / 0.686 | 0.693 / 0.692 |
| Winner of a close finish, and with one number | 0.671 / 0.691, 0.673 / 0.693, 0.657 / 0.692, 0.673 / 0.689 | 0.669 / 0.687 |

First-quarter margins are nearly unpredictable: the typical miss is 8.2 to 8.8 points, and the results themselves spread by 8.6 to 9.0. The chance of a close finish beat one number in four seasons,
by little, and not this season. #796 found no gain from expected starters, stints or the ten players on the floor, so none are used.

### The live format

`bil.live.feed` reads the league's own live files. All 1,230 regular-season games of 2025-26 from an archive we already hold were read whole:

- every one ended with the archive's own final score. #796's table has 1,216 of these games, and its final margin agrees in 1,215.
- Half of the lines were last changed within 6 seconds of the play, three quarters within 22 seconds, and 5% after about 7 minutes or more.
- To see what this costs, every fourth game was read once a minute by the same state code, but without the watcher's extra checks. In the bad case, no line was there until its last correction. Then log loss was 0.4031 instead of 0.4002,
  half of the win chances did not change, and 1% moved by 15 points or more. 2 of 41,766 reads were refused. A real feed is between the two cases, except that it can also show wrong lines, which the archive does not keep.

## Live use

`python -m bil.live.watch --live DIR --feed FOLDER` reads files that something else saves. [The site guide](../site.md) describes it. It logs each forecast with the time of the play, of the file and of the
forecast. `--score` checks the logged games against the schedule's final scores, then measures log loss and Brier score by part of the game, and delays.

A file sent again without a new play proves only that the collector runs. So a forecast stops being "live" after 5 minutes without a play, 7 in a break and 20 at half-time. In 2025-26 the longest 0.1% of waits during play were above
3.7 minutes, and the longest 1% of half-times above 16.6. A feed that sticks is therefore noticed only after those minutes.

From a saved file to a forecast, a whole game takes 6 milliseconds (median of 60 readings of one finished game), plus up to 5 seconds until the next look and up to 10 until the page asks (60 if no game is on). The feed's own delay is unknown.

**The feed (#940).** `bil.data.live_pbp` asks ESPN for each game's plays and rewrites them in the league's format. The league's own file answered 403 to this machine, while ESPN has answered
the installed jobs all season. The check used 120 finished regular-season games of 2025-26, from a GitHub copy of ESPN's answers, against the league's archived files:

- 118 games end with the same final score. In two, ESPN's plays lack the last basket, so the page keeps the last good forecast and says so.
- At 10,919 moments, 30 seconds of play apart, the margin agrees in 99.5%, who has the ball in 99.9% and the team fouls in all of them. The win chance differs in fewer than 1%, by at most 8.5 points.
- Sent again as they grew, once a minute for 60 games, the watcher takes all but 6 of 8,399 files. In those 6 a new score does not yet follow from the one before it, so the page keeps its last forecast until the plays agree. The reviewer's replay every 15 seconds held 75 of about 66,500 looks for this reason, for about 2 minutes at the longest.

ESPN gives a changed line no new time, so after a correction the page keeps its last forecast until the next play. **Not measured yet:** the delay during a real game, how often ESPN corrects a line,
and forecasts saved during games. The collector has to run on game nights first. All three are needed before any public release.

## Limits

- This season's check replays events after the league's corrections. It says nothing about live delays or wrong lines.
- **Who is on the floor is not tracked live.** #803 asks for it. #796 found no gain from it, so the forecast would not use it, and the captured line-ups come only after a game.
- States within a game are alike, so the number of states overstates the evidence. The intervals resample weeks.
- Injuries and foul trouble during a game are not seen.

## Reproduce

```sh
uv run python -m bil.evaluation.m13_inplay --states STATES --night NIGHT --feed CSV --output NEW_DIR
```

`STATES` is #796's table, `NIGHT` a finished nightly folder, `CSV` the archived 2025-26 live files. It takes about a minute.
