# Daily updating and past-only weights on xRAPM-Pure: protocol (#862)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** model, **Experimental** result.
Written after the DEV work below and before any arm built here was scored on 2023-24 to 2025-26 or against a closing line.

**Question.** #859's model updates its ratings once a week and blends xRAPM and the Kalman filter at a fixed 2/3 and 1/3. Do daily
ratings, or weights learned from past games, forecast better?

**Answer on DEV: no clear gain from either.** Daily ratings score 0.004 better on DEV and 0.001 worse over five seasons. Both are well inside
noise. Learned weights change scores by about 0.001.

## The four arms

| Arm | Ratings updated | Kalman weight |
| --- | --- | --- |
| `weekly` (#859's `xrapm4_kalman`) | once a week | 1/3 |
| `daily` | every game day | 1/3 |
| `weekly_weighted` | once a week | learned |
| `daily_weighted` | every game day | learned |

Everything else is #859's model: projected minutes, weekly scale matching, margin head, shot-quality stage and win probability fit. The
scale matching, the head and the learned weight are still refitted once a week in every arm, on the week's first game day. Weeks run Monday to Sunday.

**Daily** applies to both parts. For each day with games, xRAPM is solved again on possessions from earlier days only, with its box prior's
features rebuilt as of that day. v10 counts a box score one day late, so those features stop two days before the game. The Kalman filter and
its box prior use everything through the day before. Nothing from a game's own day is used.

**One correction in the daily arms.** v10 lists players from every loaded season, so a player's box scores can count before their first possession in
the panel, only because a later season is loaded. Independent review found one such case. The daily arms leave out box scores from before a player's first
regular-season possession, and refit xRAPM's box prior without them. Both weekly arms keep the quirk, because `weekly` must
reproduce #859. So daily against weekly also includes this small correction.

**The learned weight** is the least-squares share for the Kalman, pulled toward one half and then cut to between 0 and 1:

`w = (n × w_past + 2000 × 0.5) / (n + 2000)`

- `w_past` is the share that would have minimized squared margin error over the `n` earlier games since 2016-17, with no limits on it. A game counts under v10's
  own rule for its head: its date plus one must come before the week's first game day.
- With fewer than 200 earlier games, or if both forecasts were always the same, `w` is one half.
- 2,000 games makes the pull about as strong as believing beforehand that the weight is 0.5 give or take 0.2. Five-season scores were flat
  from 500 to 20,000, so DEV did not pick this number.
- It is a minimum-variance weight on forecast errors. The same share is used for the ratings and for the side features.

**Not included: weights on xRAPM's own four arms.** They were tried, as the issue asks, and scored worse (table below).

## Choice on DEV

1. Take `daily` unless it is more than 0.005 RMSE worse than `weekly`, on DEV or on 2018-19 to 2022-23. A tie goes to daily because it is the
   sounder design: it uses more evidence, and possession likelihood improves.
2. Take the weighted version of that arm only if it gains at least 0.005 over the five seasons and is not more than 0.005 worse on DEV.

This rule was written after seeing these numbers, so it records a choice. It is not a test. It should choose `daily`.

## Stress, once

**Guards.** The run stops unless all of these hold:

- the DEV record is the committed one, and the choice worked out again from its sealed forecasts is the same;
- all code under `src` is committed and is the version that sealed DEV;
- `weekly` reproduces #859's sealed forecasts and v10 reproduces its own, to 1e-9, and the longer data reproduces every sealed DEV forecast.

DEV itself runs with every input cut after 2022-23.

**Periods.** Gold is 2023-24 and 2024-25. Silver is 2025-26. Also both together, and each season. Intervals resample weeks, 10,000 draws,
seed 535.

**Decision.** Only the chosen arm against `weekly`, on Gold and Silver together:

| Reading | Rule |
| --- | --- |
| Beats weekly | upper 95% limit of the RMSE difference below 0, and win log loss at most 0.001 worse |
| May replace weekly as the pure challenger | difference at most +0.01, upper limit at most +0.03, and win log loss at most 0.001 worse |

Neither rule replaces v10, enrolls anything or changes a live job.

**Also reported, and unable to change the decision:** the other arms against `weekly`; every arm against v10 and against the #723 controls
`ten`, `ten_return` and `matched`, with the #723 hurdles unchanged; and the shared scorecard for each arm and period.

**Closing line (#671), run last from the sealed forecasts,** as in #859: RMSE of each arm minus the closing spread's. This is a diagnostic only.

## What was known beforehand

- **#859 scored `weekly` and its parts on Stress.** `weekly` got 13.690 and xRAPM alone 13.712, so the Kalman helped there. That hints a larger
  Kalman weight would look good on Stress. The pull toward one half comes from the issue. The issue was written after that result.
- **#831 saw Stress** and reported that recent form and faster forgetting helped in those seasons. That could favor daily updating.
- **DEV has been used heavily** by v10, #859 and this work. Small differences on it mean little.

## DEV work, including what failed

RMSE, lower is better. DEV is 2021-22 and 2022-23. "Five seasons" is 2018-19 to 2022-23. These are prototype scores; the sealed DEV file has the
final ones for the locked arms. The player-list correction above came later and moved the daily scores by less than 0.0003.

| Tried | Weekly DEV | Weekly five | Daily DEV | Daily five |
| --- | ---: | ---: | ---: | ---: |
| **Fixed 1/3 Kalman** | 12.9761 | 13.0686 | 12.9723 | 13.0701 |
| **Learned weight, pull of 2,000 games** | 12.9769 | 13.0698 | 12.9732 | 13.0713 |
| Learned, pull of 500 games | 12.9756 | 13.0706 | 12.9720 | 13.0719 |
| Learned, pull of 6,000 games | 12.9787 | 13.0699 | 12.9748 | 13.0715 |
| Learned, pull of 20,000 games | 12.9810 | 13.0707 | 12.9771 | 13.0723 |
| Fixed one half | 12.9838 | 13.0719 | 12.9797 | 13.0735 |
| Kalman alone in the ratings (weight 1) | 13.0332 | 13.1040 | 13.0274 | 13.1050 |
| Learned weights on all five arms | 12.9852 | 13.0735 | 12.9808 | 13.0738 |
| Weights learned from possessions | 12.991 to 12.995 | 13.076 to 13.079 | 12.987 to 12.991 | 13.077 to 13.080 |
| Only xRAPM daily | | | 12.9717 | 13.0677 |
| Only the Kalman daily | | | 12.9731 | 13.0671 |

- **Daily against weekly:** −0.004 on DEV (95% interval −0.022 to +0.016) and +0.001 over five seasons (−0.010 to +0.013).
- **Daily ratings are better, by little.** The blend's gain in possession log likelihood over 2018-19 to 2022-23 rises from 1,606 to 1,615.
- **The daily changes are about twice too large for games.** The best multiple of the daily change is 0.52 (standard error 0.30) over 2016-17 to 2022-23. No shrunken
  version was locked, because that estimate is too rough.
- **The trade argument has no support on DEV.** In 664 games with more than 24 minutes going to newly arrived players, daily did worse: 13.889
  against 13.844, a squared-error difference of +1.22 with standard error 0.60. This is one of several splits examined.
- **Possession weights gave the Kalman about 60%** and hurt games. They are fitted to the lineups that played, while the forecast uses projected minutes.

**A mistake was found and fixed.** The first possession comparison removed team and context effects separately for each day. With few games on a day, that
also removed real strength, and it made daily look worse. Both cadences now have them removed by week.
