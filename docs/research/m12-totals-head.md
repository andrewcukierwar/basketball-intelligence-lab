# Game and team totals head (#791)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
**Result: `full` is selected as the research totals head.** It beats the last-10 rolling rule, which had the lowest total
error in #556, on development and on every later season. Nothing is promoted, installed or enrolled.

Rules were committed before scoring: [protocol](m12-totals-protocol.md). Code: `src/bil/evaluation/m12_totals.py`.
No market line is used.

**Update (#843):** [player scoring and learned minutes](m12-totals-v2.md) were tested and gave no reliable improvement. This head stays.

## Total points

Final total, overtime included. Development is 2,460 games in 2021-22 and 2022-23 and is the only period that chose.
Stress is 3,680 games in 2023-24 to 2025-26.

| Arm | Inputs | Dev RMSE | Dev MAE | Dev CRPS | Stress RMSE | Stress MAE | Stress CRPS |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `level` | league scoring level | 19.561 | 15.383 | 10.977 | 19.909 | 15.918 | 11.225 |
| `rolling` (baseline) | last-10 points for and against | 18.834 | 14.795 | 10.549 | 18.722 | 14.928 | 10.560 |
| `state` | team pace, offence, defence | 18.590 | 14.558 | 10.415 | 18.391 | 14.690 | 10.384 |
| `players` | xRAPM offence and defence, pace, context | 18.484 | 14.479 | 10.351 | 18.282 | 14.659 | 10.311 |
| **`full`** | all groups | **18.466** | **14.463** | **10.336** | **18.214** | **14.606** | **10.288** |

RMSE change, with a 95% interval from resampling weeks:

| Comparison | Development | Gold (2023-25) | Silver (2025-26) | Stress |
| --- | --- | --- | --- | --- |
| `full` − `rolling` | −0.368 [−0.547, −0.184] | −0.456 [−0.689, −0.231] | −0.610 [−0.864, −0.339] | −0.508 [−0.685, −0.333] |
| `full` − `state` | −0.124 [−0.248, +0.011] | −0.197 [−0.325, −0.070] | −0.140 [−0.301, +0.032] | −0.177 [−0.277, −0.074] |
| `full` − `players` | −0.018 [−0.085, +0.050] | −0.129 [−0.213, −0.049] | +0.050 [−0.013, +0.119] | −0.069 [−0.132, −0.006] |

- `full` and `players` are nearly tied on development. `full` won under the rule, not by a clear margin.
- **Check against #556:** the raw rolling rule on 48-minute totals gives a MAE of 14.25, 14.28 and 14.70 on development,
  Gold and Silver. #556 reported 14.31 and 14.19 for the two development seasons, 14.28 and 14.70. On that same target
  `full` scores 13.88, 13.92 and 14.22.

## What each group adds

RMSE change when a group is removed from `full`. Positive means it helped. These are descriptions, not candidates.

| Removed | Development | Stress |
| --- | --- | --- |
| Team states | +0.180 [−0.021, +0.366] | +0.288 [+0.194, +0.379] |
| Players | +0.119 [−0.051, +0.253] | +0.154 [+0.068, +0.238] |
| Whistle | −0.027 [−0.083, +0.025] | +0.015 [−0.022, +0.054] |
| Context | +0.031 [−0.053, +0.134] | +0.014 [−0.050, +0.080] |

Team states and player ratings both matter. **Past free-throw rates and game context add nothing measurable.** Referee
crews were not tested, because no pregame assignment evidence exists (#563).

## Are the ranges honest?

Share of games inside each range for `full`:

| Range | Development | Gold | Silver | Stress |
| --- | ---: | ---: | ---: | ---: |
| 50% | 50.9% | 48.4% | 49.1% | 48.6% |
| 80% | 80.3% | 81.0% | 78.4% | 80.1% |
| 90% | 89.9% | 90.7% | 88.3% | 89.9% |

Each tenth of the forecast distribution holds 9.4–11.0% of stress games, so the shape is about right. The 80% range is
about 46 points wide. A total is hard to predict even with a better model.

## Team totals, blowouts and pace

Margin is frozen v10, unchanged. Team totals are (total ± margin) / 2, so they always add up.

| Measure | Development | Stress |
| --- | ---: | ---: |
| Team points MAE, this head | 8.937 | 9.133 |
| Team points MAE, #556 rolling rule | 9.318 | 9.513 |
| Home and away 80% range coverage | 80.3%, 80.5% | 79.0%, 79.0% |
| Games decided by 20 or more, actual | 17.2% | 21.0% |
| Same, average forecast | 17.3% | 18.9% |
| Blowout Brier score, this head | 0.1388 | 0.1603 |
| Blowout Brier score, past average rate | 0.1427 | 0.1665 |
| Pace MAE, possessions per 48 | 3.18 | 3.21 |

- The #556 rule forecasts 48-minute points, so overtime counts slightly against it in the team rows. The totals table
  above refits it for overtime, which removes that handicap.
- **Blowouts are under-forecast on stress.** They have become more common, and past errors lag behind.

## Export for later heads

`forecasts.csv` has one row for each of the 6,140 games: IDs, date, pace, margin, total, both team totals, blowout chance
and seven percentiles for each points field. It holds no result. It is private and stays outside the repository.
SHA-256 `d6b8380f7475129ab67b906603e55101a782153eb09d35afbd3bf2789f6aaad7`.

The `T-30` label means the inputs v10 uses at T−30 on past data. It is not proof that a live forecast could be delivered
by then (#783).

## Correction after review

An independent review found that the error window did not match the protocol. It was fixed and the head was rerun.
Point forecasts, RMSE, MAE and the selected arm are identical; ranges and CRPS moved slightly. The tables show the rerun.

## Weekly choice for later heads

The run now also writes `weekly_choice.csv`: team totals from the arm with the lowest error on earlier games, chosen
each week. #792 uses it, because `full` was chosen on all of development and using it there would leak that choice.
`forecasts.csv` is byte-identical.

## Limits

- For about the first 400 games of 2021-22, margin, team-total and blowout ranges also use errors from a simple
  pre-2021 margin forecast, because v10 has no earlier forecasts.

- Every season here had been seen in earlier work, though not for totals from this head. Intervals are not corrected for
  repeated use.
- Possessions come from box scores, not counted possessions.
- Five filter rates landed on an edge of their search range: team pace at the fastest, and both scoring and both
  free-throw rates at the slowest. They were chosen before development and were left as they were.
- Closing totals were not compared. #791 allows that only if #784 permits it, and #784 has no decision yet.

## Reproduce

```sh
python -m bil.evaluation.m12_totals --cache <shared.pkl> --suite <suite.pkl> --data <data> \
  --sealed <#781 predictions.json> --output <new-dir>
```
