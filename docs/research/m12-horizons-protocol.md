# Protocol for multi-year, rookie, rest and playoff forecasts (#793)

Written before any forecast was scored. Changes after that are listed at the end.
**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design unless noted. No market input and no
published rating is read.

Everywhere: development is target seasons 2021-22 and 2022-23 and is the only period that chooses. Stress is 2023-24 to
2025-26. A candidate replaces the one before it only if its development loss is lower with a clustered 95% interval below
zero. "Origin" is 1 October before a season (1 December 2020 for 2020-21). Fits use only seasons finished before the
origin.

## Part 1: offence and defence 1 to 5 seasons ahead

- **Data:** `panel-cache-v2`, regular season, 2002-03 to 2025-26, luck-adjusted response for fitting.
- **Rating at the end of a season:** ridge on that season (4,000 offence, 8,000 defence) centred on 0.9 times the previous
  rating. A player's first season is centred on −1.7 offence and −0.3 defence (#551's replacement level).
- **Forecast h seasons ahead:** a low-dimensional regression on possessions. Each player on court contributes
  `features × coefficients`, summed over the five on each side. The target is what happened on the possession, so
  nothing is scored against another estimate. Coefficients for horizon h use target seasons no later than the origin.

| Arm | Features per side |
| --- | --- |
| `carry` (baseline) | the rating, unchanged; newcomers at replacement |
| `regressed` | rating and a constant for known players and for newcomers |
| `aged` | + age curve: years below 25, between 25 and 31, above 31, at the target season |
| `exposure` | + rating × recent possessions, and recent possessions |
| `box` | + last season's per-possession box rates |

- **Score:** squared error of game margins in the target season, using the line-ups that played. Raw points. Paired by game
  and clustered by week. One arm is chosen for all five horizons, on their pooled development errors.
- **Uncertainty:** the spread of true changes around the forecast (one value per side, horizon and group: 2,000+
  recent possessions, fewer, newcomer) is estimated by EM on training target seasons. Check: estimated deviations in the target
  season fall inside their predicted 80% range between 75% and 85% of the time, for players with 1,000 possessions.

## Part 2: box-score skills 1 to 5 seasons ahead

- Thirteen rates from box scores since 1996-97: attempts, free throws, both rebounds, assists, steals, blocks, turnovers and fouls
  per 36 minutes, three-point share, and percentages for twos, threes and free throws.
- **Skill now:** exposure-weighted average with each older season counting 0.6 as much, pulled to the league rate.
- **Arms:** `carry` (that average), `regressed` (fitted slope and constant), `aged` (+ the age curve of part 1).
- Weighted by exposure, capped at 1,000 minutes or 300 attempts. Score: weighted RMSE, equal weight per statistic after dividing by
  the carry arm's RMSE. Clustered by player.
- **Uncertainty:** drift variance per horizon plus sampling variance. Check: 80% ranges cover 75–85%.

## Part 3: rookies and prospects

- **Cohorts:** players in their first season, 2015-16 to 2025-26. All inputs are dated before the origin.

| Arm | Inputs |
| --- | --- |
| `cohort` (baseline) | average of earlier first-season players |
| `draft` | + pick (log), undrafted, age, height |
| `combine` | + weight, wingspan and standing reach over height, vertical, sprint |
| `college` | + last NCAA season's rates per possession and strength of role |
| `gleague` | + G League rates before the debut season |

- Targets: the same box rates per 36 minutes (Part 2's score), and offence and defence through Part 1's possession regression.
- Missing inputs are set to the training mean with a flag. Ridge strength is chosen on earlier cohorts only.

## Part 4: missed games

**(a) Before the injury report.** For each team game, players who played in at least 5 of the team's last 10 games and
averaged 15 minutes. Target: did not play. Known at the end of the previous day: nothing from the game's own report is used.

| Arm | Inputs |
| --- | --- |
| `recent` (baseline) | share of the last 10 team games missed, and whether the last one was missed |
| `workload` | + days of rest, back-to-back, third game in four nights, minutes last game above usual, minutes in the last 7 days |
| `player` | + age, usual minutes, games missed in the last two seasons, time of season |
| `report` | + status on the last report published before the previous day ended, for the player's previous game |

Logistic regression refit each month on earlier games, 2013-14 on. Score: log loss clustered by team-week. `report` exists
only from 2021-22. Listed rest absences (`rest_load_mgmt`) are also scored separately.

**(b) Games played in a season.** Players with 500 minutes in the previous season. Beta-binomial with mean and spread fitted
on earlier seasons. Arms: `last` (last season's share), `history` (three seasons, weighted), `aged` (+ age and minutes).
Score: CRPS. Check: 80% ranges cover 75–85%.

## Part 5: playoff rotations

- Playoff games from 1996-97. Players who played in the team's last five games before that game.
- **Rule:** regular-season minutes per game are raised to a power, scaled to 240 and capped at 44. `flat` (power 1) is the
  baseline; `tight` fits the power on earlier postseasons; `round` lets it change by round; `series` also blends in minutes from the
  series so far.
- Score: mean absolute error of minutes, clustered by series.

## Limits known in advance

- NCAA links are thin before 2019-20 and G League lines start in 2018-19.
- Birth dates and heights are recent captures of fixed facts.
- Minutes, line-ups and participation in part 1's target seasons are the real ones. It measures ratings, not rosters.

## Changes after the first run

- The playoff power grid stopped at 2.0 and the best value sat on that edge. It now runs to 3.5. The choice stayed
  at 1.9–2.0.
- Minutes over the last five games were added as a reported reference for part 5. It cannot be chosen.
- Whole-game ranges for games played hold more than 80% by construction. The share they should hold is reported beside the
  actual one.

## Changes after review

The first results were seen before these changes. Each fixes an error against this protocol; no threshold moved.

- Combine files are named for the season's end, so every measurement was dated a year late. This changed the combine result.
- Skills and rookies are now chosen on mean RMSE ratios, as written above. The first version averaged squared errors.
- Skill ranges use exposure known at the origin. The first version used the target season's own minutes and attempts.
- Missed games: eligibility comes from the team's previous game, not from today's lists. The report arm reads only the previous
  game's status and trains on the same rows as the arm it is compared with. This changed its result.
- Games played: the schedule length is the known 82, and a traded player's extra games count as 82.
- The rookie ridge is tuned with inputs scaled without the tuning cohort. Playoff powers minimise the same average that is scored.
- Rookie impact is chosen step by step like every other part.
- The `box` arm of part 1 uses part 2's decayed, league-relative skills, not raw last-season rates.
- After the focused re-review: every missed-game arm now has the 2021-22-on indicator, so report status is not credited with the
  general rise in absences. Rows guessed where a game has no inactive list no longer count as listings. Games played are capped
  only at 82, not at the observed schedule. No selection changed.
