# BIL-Joint: one model in place of two (#863)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** model, **Experimental** result. These seasons have been studied many times in this
project. [Protocol](m12-bil-joint-protocol.md), fixed before Stress. Sealed records: [DEV](m12-bil-joint-dev.json), [Stress](m12-bil-joint-stress.json),
[closing line](m12-bil-joint-close.json).

## Result

**One daily model can replace the blend of xRAPM and a Kalman filter, at the same accuracy.** On Stress, `joint` passes the protocol's rule for replacing `daily` (#862) and
`weekly` (#859), and its rule for beating v10. Over all eight seasons it is level with all three.

| Margin RMSE, lower is better | v10 | `weekly` (#859) | `daily` (#862) | `joint` | Joint minus daily [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: |
| DEV, 2021-22 and 2022-23 | 12.953 | 12.976 | 12.972 | 12.974 | +0.002 [−0.026, +0.030] |
| Five seasons, 2018-19 to 2022-23 | 13.055 | 13.069 | 13.070 | 13.073 | +0.003 [−0.013, +0.018] |
| **Stress, 2023-24 to 2025-26** | 13.706 | 13.690 | 13.677 | **13.674** | **−0.002 [−0.022, +0.016]** |
| Gold, 2023-24 and 2024-25 | 13.595 | 13.597 | 13.576 | 13.565 | −0.011 [−0.033, +0.011] |
| Silver, 2025-26 | 13.925 | 13.876 | 13.876 | 13.890 | +0.014 [−0.023, +0.050] |
| All eight seasons from 2018-19 (worked out afterwards) | 13.310 | 13.313 | 13.308 | 13.309 | +0.001 [−0.012, +0.013] |

- **The gain is simplicity, not accuracy.** One model replaces two that both learned from the same possessions.
- Win log loss on Stress is 0.5792 for `joint`, 0.5797 for `daily`, 0.5803 for `weekly` and 0.5808 for v10.

## Against v10 and weekly

| `joint` minus | Stress [95% interval] | Protocol reading | DEV | Five seasons | All eight seasons (afterwards) |
| --- | ---: | --- | ---: | ---: | ---: |
| v10 | −0.031 [−0.061, −0.003] | beats it | +0.021 | +0.018 | −0.001 [−0.022, +0.018] |
| `weekly` | −0.016 [−0.043, +0.010] | may replace it | −0.002 | +0.004 | −0.004 [−0.020, +0.012] |

**The win over v10 is not settled.** `joint` was behind v10 over the five pre-Stress seasons combined and ahead in each of the three Stress seasons. Over all eight they are level.

## What the model does

- It tracks offense and defense for every player and team, and updates after every game day.
- It sees actual points, luck-adjusted points and shot-quality points for each possession, and knows that they describe the same play. Where shot data is missing it
  uses the other two.
- Each player is anchored on a box-score prior, separately for offense and defense.
- Its rating feeds the net rating and all three side features in v10's head. It uses no Core6, SDV, EPM or odds.

## Adding xRAPM back

`xrapm_joint`, two thirds daily xRAPM and one third `joint`, scores 13.681 on Stress and 13.309 over eight seasons. It was slightly better than `joint` on DEV and slightly
worse on Stress. So there is no reason to keep the second model. It was reported only and could not have been chosen.

## Against the #723 controls, Stress

| Minus control | v10 | `weekly` | `daily` | `joint` |
| --- | ---: | ---: | ---: | ---: |
| `ten` | −0.390 | −0.406 | −0.419 | −0.421 |
| `ten_return` | −0.187 | −0.203 | −0.216 | −0.218 |
| `matched` | −0.189 | −0.205 | −0.218 | −0.221 |

All five models pass all six #723 hurdles.

## Closing line, diagnostic only

All 3,680 Stress games have a closing spread. The close scores 13.669.

| Minus the close | Difference [95% interval] |
| --- | ---: |
| v10 | +0.037 [−0.040, +0.116] |
| `weekly` | +0.022 [−0.058, +0.105] |
| `daily` | +0.008 [−0.071, +0.088] |
| `joint` | +0.006 [−0.073, +0.083] |

None is shown to be better or worse than the close. The close can use news after the forecasts' cutoff.

## Player ratings for M13 (#797)

The run writes offense, defense, net and their standard errors for every tracked player before every game day from October 2016 to April 2026, about one million rows. The
file is private: `bil-863-out/stress/ratings.parquet`.

- Units are points per 100 possessions against the average tracked player. Higher is better for both offense and defense.
- The net rating's standard error is 1.4 to 1.8 in April 2026. It includes a 1.4 multiplier, because the filter alone was too sure of itself on 2018-19 to 2022-23. The
  multiplier was not checked on later seasons.

## Recommendation

Use `joint` as the self-contained challenger in place of `daily`, if the maintainer enrolls one. The accuracy is the same, there is one model to run, and it gives player
ratings with uncertainty. v10 stays the main model and nothing live changes.

Rebuilding the whole history takes about 15 to 25 minutes on the Mac mini. A live version would keep the last state and add one day.

## Checks

| Check | Result |
| --- | --- |
| v10 against its sealed forecasts | largest gap exactly 0 |
| DEV forecasts remade with three more seasons of data | largest change exactly 0 |
| `weekly` and `daily` | read from #862's sealed runs, checked against its committed records |
| #859's weekly ratings after the shared-code edits | largest change exactly 0 |
| Latest possession in the model before any forecast day | at least one day before |
| Filter against a direct solve and a plain dense filter | equal to within 0.000001 |
| Independent review before Stress (GPT-6.3 Astra, medium effort, through Freehand) | blocked once, then clear to score |

The review found two real errors in the first version. It treated a stand-in as measured shot data where there was none, and its standard errors described the wrong
quantity. Both were fixed before Stress. DEV scores moved by less than 0.001.

## Limits

- DEV was used heavily, and earlier work had already looked at Stress. `daily` had shown that daily filtering helps there, which favors this design. Only new games
  can confirm the result.
- On 2025-26 alone, `joint` is 0.014 behind `daily`. The interval includes zero.
- Possessions both train the box prior's coefficients and move a player's own rating, as in #859 and v10.
