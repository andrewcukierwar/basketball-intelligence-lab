# Daily updating and past-only weights on xRAPM-Pure (#862)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** model, **Experimental** result. These seasons have been studied many times in this
project. [Protocol](m12-xrapm-daily-protocol.md), fixed before Stress. Sealed records: [DEV](m12-xrapm-daily-dev.json), [Stress](m12-xrapm-daily-stress.json),
[closing line](m12-xrapm-daily-close.json).

## Result

**Daily updating may replace weekly updating. Learned weights should not be used.** `daily` was chosen before Stress. It passes the protocol's rule for replacing
`weekly`, but it narrowly misses the rule for beating it.

| Margin RMSE, lower is better | v10 | `weekly` (#859) | `daily` | Daily minus weekly [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| DEV, 2021-22 and 2022-23 | 12.953 | 12.976 | 12.972 | −0.004 [−0.022, +0.016] |
| Five seasons, 2018-19 to 2022-23 | 13.055 | 13.069 | 13.070 | +0.002 [−0.010, +0.013] |
| **Stress, 2023-24 to 2025-26** | 13.706 | 13.690 | 13.677 | **−0.013 [−0.028, +0.001]** |
| Gold, 2023-24 and 2024-25 | 13.595 | 13.597 | 13.576 | −0.020 [−0.038, −0.002] |
| Silver, 2025-26 | 13.925 | 13.876 | 13.876 | −0.000 [−0.024, +0.022] |
| All eight seasons from 2018-19 (worked out afterwards) | 13.310 | 13.313 | 13.308 | −0.004 [−0.014, +0.005] |

- **The gain is small and not proven.** The Stress interval just includes zero, and over eight seasons the gain is 0.004.
- Win log loss on Stress is 0.5797 for `daily`, 0.5803 for `weekly` and 0.5808 for v10.

## Against v10

`daily` minus v10 on Stress is −0.029 [−0.051, −0.009]. This was a reported comparison, not the decision, and it is not evidence that `daily` is the better
model. Before Stress the difference went the other way: +0.019 [−0.013, +0.051] on DEV and +0.016 [−0.003, +0.033] over five seasons. Over all eight seasons it is −0.002
[−0.016, +0.012].

## Learned weights

| Stress RMSE | Difference [95% interval] |
| --- | ---: |
| `weekly_weighted` minus `weekly` | +0.0005 [−0.0005, +0.0016] |
| `daily_weighted` minus `daily` (point estimate only) | +0.0004 |

The learned Kalman share averages 26% to 39% by season, so it lands near the fixed one third. Weights on xRAPM's own four arms, and weights fitted to possessions, did
worse on DEV and were never scored on Stress.

## Against the #723 controls, Stress

| Minus control | v10 | `weekly` | `daily` |
| --- | ---: | ---: | ---: |
| `ten` | −0.390 | −0.406 | −0.419 |
| `ten_return` | −0.187 | −0.203 | −0.216 |
| `matched` | −0.189 | −0.205 | −0.218 |

All five models pass all six #723 hurdles.

## Closing line, diagnostic only

All 3,680 Stress games have a closing spread. The close scores 13.669.

| Minus the close | Difference [95% interval] |
| --- | ---: |
| v10 | +0.037 [−0.040, +0.116] |
| `weekly` | +0.022 [−0.058, +0.105] |
| `daily` | +0.008 [−0.071, +0.088] |

None is shown to be better or worse than the close. The close can use news after the forecasts' cutoff.

## What daily updating does and does not do

- It changes a forecast by a third of a point on average on Stress.
- Possession likelihood improves on 2018-19 to 2022-23, from 1,606 to 1,615. The ratings are better, but by little.
- On 2018-19 to 2022-23 it did **not** help after trades and debuts, which the issue gave as a reason for it. The protocol has the numbers.

## Recommendation

Use `daily` as the self-contained challenger in place of `weekly`, if the maintainer enrolls one. It needs possession and box-score updates every
game day, not once a week. v10 stays the main model and nothing live changes.

## Checks

| Check | Result |
| --- | --- |
| `weekly` against #859's sealed forecasts, DEV and Stress | largest gap exactly 0 |
| v10 against its sealed forecasts | largest gap exactly 0 |
| DEV forecasts remade with three more seasons of data | largest change exactly 0 |
| Latest possession in the Kalman filter before any forecast day | at least one day before |
| Independent review before Stress (GPT-6.3 Astra, medium effort, through Freehand) | blocked once, then clear to score |

The review found that v10's player list depends on later seasons, so one player's box scores counted too early. The daily arms fix this. It moved DEV scores by less than
0.0003. v10 and both weekly arms still have it, because they must match sealed results.

## Limits

- DEV was used heavily, and #831 and #859 had already looked at Stress. Only new games can confirm this result.
- All of the Stress gain over `weekly` comes from Gold. Silver shows no difference.
