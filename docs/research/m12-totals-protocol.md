# Protocol for the game and team totals head (#791)

Written before any score was computed. Changes after that are listed at the end.
**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design.

## Target and games

- **Primary target:** final total points, overtime included. **Secondary:** total scaled to 48 minutes, as in #556.
- Team totals are home and away final points.
- Same 6,140 games, `Return-EB-v6` minutes and T−30 injury reports as v10. Development is 2021-22 and 2022-23
  (2,460 games) and is the only period that chooses. Stress is 2023-24 to 2025-26 (3,680) and is reported.
- 2016-17 and 2017-18 warm up the team states. 2018-19 to 2020-21 train the first coefficients.

## Clock

- Team and league states use games finished before the game day. Ratings are v10's weekly xRAPM maps.
- Coefficients and error spreads are refit weekly on games finished before the week's first game day.
- No referee input: no pregame assignment evidence exists (#563). No market input.

## Inputs

| Group | Inputs |
| --- | --- |
| Rolling | last-10 points for and against, the #556 rule that had the lowest total error there |
| Team states | league pace and scoring level; each team's pace, offence and defence, adjusted for opponent |
| Players | projected-minutes sums of xRAPM offence and defence, kept separate, scaled by expected pace |
| Whistle | league and team free-throw attempts drawn and allowed, adjusted for opponent |
| Context | back-to-backs, altitude, neutral site, days into the season, expected mismatch, usual minutes (last 10 games) missing from the projection |

Possessions are estimated from box scores (field goal attempts − offensive rebounds + turnovers + 0.44 × free throw
attempts), averaged over both teams and scaled to 48 minutes.

The states are one-step filters. Their learning rates and the share kept between seasons are chosen on 2016-17 to
2020-21 one-step error, before development starts, and then fixed.

## Arms

Every arm passes through the same weekly ridge head on top of the league level, so they differ only in inputs. The
penalty is picked each week from {10, 100, 1000} on earlier forecasts. Past games lose half their weight every 365 days.
The head needs 400 finished games before its first forecast.

| Arm | Inputs | Role |
| --- | --- | --- |
| `level` | none | floor |
| `rolling` | Rolling | **baseline to beat** |
| `state` | Team states | candidate |
| `players` | Players, pace state, Context | candidate |
| `full` | Team states, Players, Whistle, Context | candidate |

Three candidates, no more. Removing one group at a time from `full` is a description, not a candidate.
The raw #556 rolling rule is also scored on its own 48-minute target, to check that it reproduces #556.

**Rule:** a candidate advances if its development total RMSE is below `rolling`, its MAE is not higher, and its average
CRPS is not higher. The lowest RMSE among those wins. If none qualifies, `rolling` is kept.

## Outputs

- **Total** from the chosen arm. **Margin** from frozen v10, unchanged. Team totals are (total ± margin) / 2, so they
  always add up.
- **Spread of outcomes:** percentiles from the head's own past errors over the three latest seasons.
- **Blowout probability:** chance that the final margin is 20 or more either way, from v10's past errors.
- One row per game with pace, totals, margin, blowout chance and percentiles, and no result.

## Scoring

MAE, RMSE and bias; CRPS; coverage of 50%, 80% and 90% intervals; PIT by tenths; Brier score for blowouts against the
past base rate. Paired differences use a week-clustered bootstrap (10,000 draws, seed 535). Reported for development,
Gold (2023-24, 2024-25), Silver (2025-26) and stress.

## Changes after the first scored run

An independent review compared the code with this page. The arms, inputs, penalties and rule did not change.

- **Error window:** the code used 1,095 days. It now uses this season and the two before it, as written above.
- **Early v10 errors:** v10 has no forecasts before 2021-22. Until 400 of its errors are known, margin, team-total and
  blowout ranges also use errors from a simple pre-2021 margin forecast built from the same ratings. This was not
  written down before scoring.
- **Daily inputs:** team states use yesterday's finished games, as written above. Weekly fits are stricter and wait one
  more day.

## Not used

Closing totals are not used. #791 makes them conditional on #784, which has no decision yet.
