# Protocol for calibrated player stat lines (#792)

Written before any score was computed. Changes after that are listed at the end.
**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** design.

## Rows and target

- Eight stats: points, rebounds, assists, threes, steals, blocks, turnovers and personal fouls.
- One row per player with projected `Return-EB-v6` minutes, in v10's 6,140 games. Those minutes already use the T−30
  injury reports (#669, with the SportsDataverse gap fill), so a player listed out has none.
- **Primary sample:** players who played. A line on a player who sits is normally void.
- **Secondary sample:** every projected player, with zero for those who sat. Players who played without projected
  minutes are counted, not scored.
- Development is 2021-22 and 2022-23 and is the only period that chooses. Stress is 2023-24 to 2025-26.

## Clock

Skills and recent rates use games before the game day. All fitted numbers are refit weekly on games finished before the
week's first game day. Rows from 2018-19 to 2020-21 only train.

## Means

Expected count = rate per 36 minutes × projected minutes / 36 × a learned adjustment. The adjustment is linear in the
inputs below, fitted per stat by ridge on past rows with a 365-day half-life. Its penalty is picked each week from
{30, 300, 3000} on earlier error.

| Arm | Rate | Adjustment inputs |
| --- | --- | --- |
| `recent` (baseline) | last 10 appearances per minute, #557's rule | level, projected minutes, listed as uncertain |
| `kalman` | DARKO+ v2 filtered skills (#812) | same |
| `environment` | same | + expected pace, own and opponent team totals, blowout chance for players over 28 minutes, all from #791 |
| `redistribution` | same | + usage vacated by teammates listed out, and the same times the player's own scoring rate |

- The DARKO+ filter settings were fitted on 2008-09 to 2017-18 and are reused as saved.
- **Vacated usage:** for each teammate listed out at T−30, average minutes over the team's last 10 games (zero when
  absent) times his rate for that stat, divided by the active team's expected total. Nobody is treated as absent
  because of a projection or a guess, which was the flaw in #558, #559 and #609.
- The size of the boost is learned, so the team's level is calibrated on past games instead of assumed.

**Rules, per stat, on development, played rows:**

1. `kalman` replaces `recent` if its RMSE is lower and its CRPS is not higher.
2. `environment` replaces the winner of 1 on the same test. (It uses Kalman rates, so it is considered only if 1 passes.)
3. `redistribution` replaces `environment` only on the evidence of **slates with vacated minutes of 20 or more**. Its
   RMSE must be lower there with a week-clustered 95% interval entirely below zero, and its CRPS not higher.

## Distributions

For each stat's selected mean, on players who played:

| Arm | Shape |
| --- | --- |
| `poisson` (baseline) | variance equals the mean |
| `negbin` | negative binomial; extra variance fitted on past rows in three projected-minutes groups (under 18, 18–28, over 28) |
| `recalibrated` | `negbin` with its percentiles corrected by where past results fell |

The arm with the lowest development CRPS is chosen per stat, if its log score is also no worse than `poisson`.

## Scoring

RMSE, MAE and bias; CRPS; log score; pinball loss at 10, 25, 50, 75 and 90%; coverage of 50% and 80% ranges; and the
Brier score of the chance to go over a half-point line set at the baseline's own expected count. Intervals use a
week-clustered bootstrap (10,000 draws, seed 535). No market line is used.

## Changes after the first scored run

An independent review of the first run led to these changes. They correct errors; no rule for choosing an arm changed.
Everything was rerun, and the only selection that moved is turnovers (`kalman` to `redistribution`).

- Team totals come from the #791 arm that led on earlier games, chosen each week, not from the arm chosen on all of
  development.
- The points-environment scaling constant is a fixed 15.0, not an average over seasons.
- The log score uses exact chances. The recalibrated shape mixes in 0.1% of the uncorrected one so none is zero.
- Exactly 28 projected minutes is in the middle group, as written above, and `poisson` is a true Poisson.
- Players who appeared without projected minutes are counted and reported.
