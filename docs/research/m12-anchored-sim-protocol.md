# Protocol for the anchored game and player simulator (#795)

Written before the simulator was scored. Changes after that are listed at the end.
**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design.

## What it replaces

#568, #569 and #645 built scores from the bottom up, one possession at a time. Margin RMSE was about 15.3–15.8 and
speed about 570 draws a second. This version starts from the calibrated heads and draws whole-game event counts, so
scores and players agree in every draw.

**Targets were remeasured.** The issue's targets came from 40 games. On the 2,460 development games, using the #791 and
#792 forecasts:

| Quantity | Issue | Full development |
| --- | ---: | ---: |
| Correlation of home and away points errors | +0.45 | +0.32 |
| Mean covariance of points errors between two of a team's top five by projected minutes | +9.03 | −1.8 |

The negative sign is expected: teammates share a limited number of shots.

## Anchors

- Team points, margin and pace: #791 `forecasts.csv` (margin is frozen v10).
- Player means, given that he plays: #792 `lines.csv`. Minutes: `Return-EB-v6` for today, T, not a reference roster.
- Shot mix, free throws and the offensive share of rebounds: DARKO+ v2 skills, before the game day.
- When a team's player means do not add up to its team points, the team wins. Points, threes and assists are scaled
  together.

## One draw

1. Draw a shared pace, a shared shooting level, a shared whistle level and one shooting level per team.
2. Each team's possessions split into turnovers, free-throw trips and shots. Missed shots can be rebounded by the
   offence and become new shots. Steals come out of opponent turnovers, blocks out of opponent misses, and fouls include
   every opponent free-throw trip.
3. If a team trails by 1–3 at the end, a miss sometimes becomes the tying make. Tied games play five-minute overtimes.
4. Draw who plays, then minutes centred on T. Regulars lose minutes as the final margin grows. Minutes sum to
   240 + 25 per overtime, and nobody exceeds the length of the game. That is enough for a valid five-man rotation to
   exist.
5. Share every team count among players by expected rate, drawn minutes and a random form term. A scorer cannot assist
   himself. Nobody has more than six fouls.

Each draw is checked: points equal twos, threes and free throws; possessions, rebounds, steals, blocks and assists
balance; players sum to their team. A failed draw stops the run. Nothing is rescaled afterwards.

## Fitting and test

- **Development (2021-22, 2022-23) sets every constant:** the spreads, late-tie chance, chance of playing, minutes
  spread, loss of minutes in blowouts and form terms. They are fitted to moments, not to scores.
- **Stress (2023-24 to 2025-26) is the held-out test.** It is run once, at 1,000 draws a game, after the constants are
  saved. The heads themselves chose their arms on development, so development scores are not a test.

| Arm | Difference |
| --- | --- |
| `anchored` | everything above |
| `no_shared` | no shared pace, shooting or whistle; team spread raised to match |
| `no_script` | minutes do not depend on the margin |
| `independent` | the anchored player draws shuffled, so stats and players are unrelated |

## Checks set in advance, on stress

| Check | Pass |
| --- | --- |
| Accounting | no failed draw |
| Anchors | average simulated total and margin within 0.25 points of #791; RMSE no more than 0.05 worse |
| Home and away correlation | within 0.05 of the real one |
| Top-five points covariance | same sign as the real one and within 1.5 |
| Ranges | 80% ranges for total and margin hold 77–83% |
| Player means | RMSE no more than 1% above #792, per stat |
| Combined stats | CRPS for points + rebounds + assists below `independent`, with the 95% interval below zero |
| Speed | a 1,230-game season at 1,000 draws a game in five minutes on one core |

Every result is reported, including failures. Intervals use a week-clustered bootstrap (10,000 draws, seed 535). No
market line is used.
