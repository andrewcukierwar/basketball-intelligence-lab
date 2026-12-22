# Protocol for partial-game and live forecasts (#796)

Written before any forecast was scored. Changes after that are listed at the end.
**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design.

## Data

- Regular-season games from 2021-22 to 2025-26 whose event stream passed review. Games without one are counted.
- Event builds are the ones the possession panel already pins, checked by hash.
- **A state** is the moment a possession starts: clock, score, who has the ball, team fouls in the period, each player's
  fouls and the ten players on court. It uses only events before that moment.
- Pregame margin is frozen v10. Pregame total is #791's weekly choice. Player ratings are v10's weekly xRAPM offence and
  defence, from the latest week before the game.
- This is recorded play-by-play, corrected after the game. It is not proof that a live feed could supply the same states
  in time.

## Clock

All coefficients and spreads are refit weekly on games finished before the week's first game day, starting from 2021-22.
Forecasts begin once 400 games are known, so early 2021-22 only trains. Development is the rest of 2021-22 and 2022-23
and is the only period that chooses. Stress is 2023-24 to 2025-26.

## Part 1: first quarter and first half, before tip-off

Targets: home margin and total points in the first quarter and in the first half.

| Arm | Inputs |
| --- | --- |
| `scaled` (baseline) | pregame margin or total times a fitted share |
| `starters` | + how much better the expected starting five is than the team's full rotation, against the opponent's |
| `script` | + the same comparison using each coach's recent share of that period played by each projected player |

- Expected starters are the five projected players who started most often in the team's last 10 games. T−30 confirmed
  line-ups do not exist for these seasons. A run with the actual starters is reported as an upper limit and cannot be
  chosen.
- Totals use the sum of offence minus defence in place of the net rating.
- An arm replaces the one before it only if development RMSE is lower with a week-clustered 95% interval below zero.

## Part 2: clutch play

Clutch means the last five minutes of the fourth quarter or overtime with the score within five.

1. Describe it against the rest of the fourth quarter: possession length, free throws and turnovers per possession, and
   the share of shots taken by a team's top scorer on court.
2. Test it: does giving clutch states their own coefficients and spread improve the live model's log loss there?

## Part 3: live win probability, spread and total

Expected remaining margin is linear in the inputs below, each multiplied by a function of time left. The spread of
errors depends on time left. Win probability is the normal chance that the final margin is above zero.

| Arm | Inputs |
| --- | --- |
| `clock_score` (baseline) | time left and current score |
| `pregame` | + pregame margin (or total) |
| `possession` | + who has the ball, and the bonus |
| `lineup` | + net rating of the ten on court against each team's projected rotation, and regulars in foul trouble |
| `clutch` | + separate coefficients and spread in clutch states |

- Scored once a minute: the first state at or after each minute of regulation. Clutch states are scored on every
  possession. Overtime is reported apart.
- Main scores: log loss and Brier for the winner, RMSE for final margin and final total.
- An arm replaces the one before it only if development log loss is lower with a week-clustered 95% interval below
  zero. `clutch` is judged on clutch states only.
- Reliability is reported in ten bins.

## Also reported

#795 assumed that part of an unexpected lead is given back in the next quarter. Here that is measured from real
quarter scores.

Intervals use a week-clustered bootstrap (10,000 draws, seed 535). No market line is used.

## Changes after the first scored run

An independent review found errors in the first run; the [report](m12-live.md) lists them. Rules that were unclear are
now read as follows. No selection changed.

- `clutch` is tested on top of whichever arm is selected, so it is always tested.
- Clutch states include overtime everywhere.
- A coach is the assigned head coach. Without recent games under that coach, projected minutes are used.
