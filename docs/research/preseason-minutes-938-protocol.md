# Opening-week minutes from preseason games: protocol (#938)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Written before scoring.

**Question.** Do preseason box scores improve projected minutes and player stat lines in each team's first five games?

**Data.** Preseason player minutes from the licensed mirror, 2005-06 to 2025-26 without 2019-20 (`stats-mirror-936-v2`). Earlier files hold no
minutes. Every preseason game with a date was played before opening night.

**Model.** One row for each candidate and team game 1 to 5. A candidate played for the team in the preseason or earlier this season, or
finished last season there and has not played for another team since. The target is his minutes, scaled to 240 a team, zero if he did not play.
The learner is #835's `trees`, trained on all earlier seasons since 2005-06.

| Inputs | Arm `plain` | Arm `preseason` |
| --- | --- | --- |
| Last season: minutes in his last ten and in all his games, games played, same team or not | yes | yes |
| This season so far: average and latest minutes, games played, games missed, team game number | yes | yes |
| Preseason: share of games played, average, last two games, latest game, team's number of games | no | yes |

`plain` also loses the candidates that only the preseason reveals. Players listed as out on the 30-minute report get zero in every arm.

**Compared with** v10's own minutes (`base`) and #835's `trees`, on the same games.

**Measures**

- **Misplaced minutes:** half the sum of absolute errors over everyone projected or playing, per team game.
- **Stat lines:** CRPS of the eight stats on #792's rows for these games, given that the player appears. The model is then trained on players
  who appeared. The reference is #837's `played` minutes. Players whom v10 does not project have no line and are left out.

**Rule.** 2018-19 and 2020-21 to 2022-23 choose. 2023-24 to 2025-26 are reported once. 2019-20 is reported apart, because it has no preseason
file here. Team-seasons are resampled 10,000 times, seed 535. `preseason` is adopted for opening-week minutes if its 99% interval against each of
`base`, `trees` and `plain` is below zero, and for stat lines if its 99% interval against `played` is below zero.
Margins are not scored again: #913 found no change (0.000 [−0.004, +0.006]).
