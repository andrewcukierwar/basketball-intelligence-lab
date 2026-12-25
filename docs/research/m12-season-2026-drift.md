# Why the 2026-27 forecasts ran high

**Evidence class: Inferred.** This describes the season for issue #933. No model, setting or
calibration was changed, and none may be fitted to 2026-27, which is the confirmatory season.

The #864 replay through 21 December had two biases: every candidate favoured the home team by about
0.55 points, and the `full` totals head was 2.09 points too high.

**The totals bias is a real change in play, mostly pace. The home bias is within noise.** The numbers
below are regular-season box scores, each season's first 452 games, which is where 2026-27 stood
after 23 December. Neutral-site games are left out of the home margin.

| Season | Home margin | Home wins | Total points | Total, rest of season |
| --- | --- | --- | --- | --- |
| 2021-22 | 1.96 ± 0.70 | 54.6% | 215.8 | 224.4 |
| 2022-23 | 3.29 ± 0.62 | 61.4% | 226.3 | 231.1 |
| 2023-24 | 2.52 ± 0.69 | 56.8% | 230.8 | 227.0 |
| 2024-25 | 1.82 ± 0.71 | 55.5% | 225.8 | 228.7 |
| 2025-26 | 1.65 ± 0.72 | 55.2% | 233.3 | 230.0 |
| **2026-27** | **0.99 ± 0.73** | **50.3%** | **225.2** | not played |

(± is one standard error. The standard error of a total is about 0.9.)

## Totals

Scoring fell by 8.1 points a game from the same stretch of 2025-26. Averaged over every order of
changing one part at a time:

| Part | 2025-26 | 2026-27 | Points a game |
| --- | --- | --- | --- |
| Possessions per team | 101.6 | 99.1 | −5.6 |
| Two-point shooting | 54.8% | 54.0% | −1.6 |
| Three-point shooting | 35.9% | 35.6% | −0.7 |
| Free-throw shooting | 78.7% | 77.8% | −0.4 |
| Free throws per possession | 0.243 | 0.242 | −0.1 |
| Share of shots that are threes | 41.4% | 43.0% | 0.0 |
| Shots per possession | 0.880 | 0.882 | +0.4 |

- Pace fell inside the season too: 101.8 possessions in October, 98.6 in November, 98.3 in December.
- Whistles are not the cause. Fouls (42.6 a game against 42.0) and free throws are level.
- A model that learns pace from earlier seasons starts too high and follows the fall with a delay.
  That would fit a bias of about 2 points, a quarter of the fall, but was not tested.

## Home advantage

The home margin is 0.7 points below last season's, with a standard error of 1.0 for the difference.
A 0.55-point bias is less than one standard error of the season's own margin. The home edge has also
shrunk over several seasons, so a small lasting fall cannot be ruled out. Even a whole season leaves a
standard error of about 0.4.

## What to do

Nothing now. Check both biases again at the season's end. A future totals model could follow the
league's pace faster, but that must be chosen on seasons before 2026-27.
