# v10 earlier in the day (#833)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
[Protocol](m12-early-protocol.md), committed before scoring. Nothing was tuned or chosen. Lines are read for scoring only (ADR-0084).

**Answer: promising, not proven.** With only day-before injury reports, v10 scores about 0.1 RMSE better than the stored opening lines.
But the earlier period's gain comes entirely from 2021-22, a season v10 was built on, and the later gain's interval includes zero.
**This is not evidence of a bettable edge.** Nobody knows when those opening lines were posted.

## What late news is worth

| Injury reports up to | RMSE, 2018-19 to 2022-23 | RMSE, 2023-24 to 2025-26 | Later, against v10 | Teams with a report, later |
| --- | ---: | ---: | --- | ---: |
| 24 hours before tip | 13.153 | 13.863 | +0.157 [+0.081, +0.236] | 74% |
| 6 hours | 13.108 | 13.776 | +0.070 [+0.020, +0.119] | 91% |
| 2 hours | 13.063 | 13.735 | +0.029 [−0.015, +0.070] | 99% |
| 30 minutes (v10) | 13.055 | 13.706 |  | 99% |

Most of the value arrives by two hours before tip.

## Against the lines, on rested games

Games where neither team played the day before: 3,673 earlier and 1,694 later. Opening lines are missing for 2023-24 and part of
2022-23.

| Forecast | 2018-19 to 2022-23 | Against the opening line | Later | Against the opening line |
| --- | ---: | --- | ---: | --- |
| Opening line | 13.242 |  | 13.753 |  |
| v10, 24 hours | 13.157 | −0.085 [−0.171, −0.001] | 13.638 | −0.116 [−0.258, +0.039] |
| v10, 6 hours | 13.114 | −0.127 [−0.212, −0.045] | 13.558 | −0.195 [−0.322, −0.069] |
| v10, 2 hours | 13.113 | −0.129 [−0.219, −0.040] | 13.524 | −0.229 [−0.373, −0.090] |
| v10, 30 minutes | 13.100 | −0.141 [−0.234, −0.050] | 13.517 | −0.237 [−0.369, −0.106] |
| Closing line | 13.087 | −0.154 [−0.215, −0.096] | 13.524 | −0.229 [−0.312, −0.145] |

**Picking the right side of the opening line, 24-hour run.** Break-even at usual prices is 52.4%.

| Gap from the line | 2018-19 to 2022-23 | Later |
| --- | --- | --- |
| Any | 54.0% [52.3%, 55.6%] of 3,622 | 52.6% [50.0%, 55.2%] of 1,693 |
| 2 points or more | 56.7% [54.3%, 59.1%] of 1,483 | 56.8% [52.9%, 60.8%] of 711 |
| 4 points or more | 59.4% [55.2%, 63.7%] of 414 | 58.5% [51.1%, 65.9%] of 193 |

## By season, 24-hour run, rested games

| Season | Games | Opening line | v10, 24 hours | Closing line |
| --- | ---: | ---: | ---: | ---: |
| 2018-19 | 882 | 12.94 | 12.90 | 12.77 |
| 2019-20 | 774 | 12.52 | 12.57 | 12.49 |
| 2020-21 | 687 | 13.66 | 13.74 | 13.45 |
| 2021-22 | 851 | 14.11 | 13.73 | 13.79 |
| 2022-23 | 479 | 12.73 | 12.65 | 12.78 |
| 2024-25 | 840 | 13.74 | 13.67 | 13.54 |
| 2025-26 | 854 | 13.77 | 13.60 | 13.51 |

- v10 beats the opening line in five of seven seasons. It loses in 2019-20 and 2020-21.
- **Without 2021-22 the earlier gain is gone:** 12.978 against 12.969 for the opening line. v10 was built on that season.
- The closing line beats this run in five of seven seasons.

## Why this may not be a real edge

- **Only the injury-report clock moved.** Roster moves are used through the day before the game, by effective date, and the SDV rating may be
  dated game day (it holds no game-day results). So this is v10 with older injury reports, not a full 24-hours-ahead forecast.
- **The cutoff counts back from the first printed tip.** When a game moved earlier, a report can be newer than the label says. Two
  examples are 20 and 23 hours before the final tip.
- **No posting times.** Every stored opening line is labelled "open" by its source with no clock. A line posted two days ahead would have
  known less than this run does.
- **Mixed sources.** Openers come from three different sources, some a consensus and some a single unnamed book.
- **No limits or prices.** Early lines take small bets, and the odds at those lines were not checked.
- All these seasons had been seen before in this project.

## What would settle it

Record timed lines and seal v10's forecast before them. **Correction (#783):** this page first said 300 games would be enough. Confirming a
margin gain this small would take about 6,900. Measuring whether the line later moves toward the forecast needs far fewer, and is the main
measure in the [proposed test](m12-pure-prospective-plan.md).

## Reproduce

`python -m bil.evaluation.m12_early forecast --lead 1440` (also 360, 120, 30), about three minutes each, then `score --lines …`. The 30-minute
run must match v10 to 1e-9 or scoring stops.
