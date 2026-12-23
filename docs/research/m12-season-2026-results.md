# The M12 candidates on 2026-27 to date (#864)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** [Protocol](m12-season-2026-protocol.md) and
[freeze](m12-season-2026-freeze.json) were committed before the build, and [file hashes](m12-season-2026-sealed.json) before the single scoring run.
Every number is in the [record](m12-season-2026-results.json).

**Decision: `joint_context` (BIL-Joint Context) with the `full` totals head.** They feed #865 and M13. The fixed rule selects them because
no model below `joint_context` in the preferred order was shown to be better. That does not show it is the best: this sample is too small.

**No sign of overfitting by the protocol's test.** Each candidate beat the plain ratings by an ordinary amount.
One caution: against closing lines this was the weakest of the seven seasons compared.

433 games, October 20 to December 21, 2026. Differences are paired by game. Intervals are 95%, clustered by ten weeks.

## Margins and wins

| Model | Margin RMSE | MAE | Win log loss | Brier | Calibration slope |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`joint_context`** | 13.949 | 10.844 | 0.6139 | 0.2129 | 0.96 |
| `joint` | 13.943 | 10.832 | 0.6135 | 0.2127 | 0.98 |
| `v10`, without its six outside ratings | 13.982 | 10.862 | 0.6135 | 0.2126 | 0.96 |
| Reference: `pure` | 13.920 | 10.787 | 0.6120 | 0.2118 | 0.99 |
| Reference: `plain` | 14.117 | 11.037 | 0.6250 | 0.2184 | 0.82 |

| Difference | RMSE | Log loss |
| --- | --- | --- |
| `joint_context` − `joint` | +0.006 [−0.007, +0.019] | +0.0004 [−0.0004, +0.0014] |
| `joint_context` − `v10` | −0.033 [−0.090, +0.022] | +0.0003 [−0.0029, +0.0037] |
| `joint` − `v10` | −0.039 [−0.086, +0.008] | −0.0001 [−0.0031, +0.0031] |
| `joint_context` − `plain` | −0.168 [−0.338, −0.014] | −0.0111 [−0.0242, +0.0021] |

- **This sample does not separate the candidates.** `pure`, #862's daily xRAPM-Pure, has the best score of all. It was entered as a reference and could not be
  chosen; its lead over `joint` is 0.023 points [−0.008, +0.058 for `joint` − `pure`].
- **#868's context adjustment did not help this season** (+0.006). It helped in five of the seven earlier seasons to the same date.
- **All candidates overrated home teams**, by 0.50 to 0.59 points and 3.1 to 3.4 percentage points of win chance. `plain` did too.
- v10 ran without its six outside ratings, which have no feed this season, so nothing here describes the full v10.

## Is it overfitted?

RMSE gain over `plain`, from each season's start to December 21:

| Model | 2018 | 2019 | 2021 | 2022 | 2023 | 2024 | 2025 | **2026** |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `joint_context` | 0.189 | 0.251 | 0.160 | 0.051 | 0.294 | 0.180 | 0.312 | **0.168** |
| `joint` | 0.178 | 0.255 | 0.158 | 0.056 | 0.276 | 0.177 | 0.305 | **0.174** |
| `v10` | 0.147 | 0.190 | 0.221 | 0.056 | 0.240 | 0.133 | 0.204 | **0.135** |

Years are when a season starts. **Neither warning is raised for any candidate:** no gain is below every earlier season's, and none is clearly worse than `plain`.

Raw RMSE is higher than in any of those seasons (12.24 to 13.55 for `joint_context`). The closing line's own error, 13.77, is also the highest of the
seven seasons with lines, consistent with a season that is harder to predict.

## Totals

| Head | RMSE | MAE | Bias |
| --- | ---: | ---: | ---: |
| **`full`** (#791) | 17.998 | 14.393 | +2.09 |
| `scorers` (#843) | 18.087 | 14.464 | +2.29 |

`scorers` − `full`: +0.089 this season [−0.082, +0.296]; −0.045 pooled over 9,500 games [−0.081, −0.007]. The rule needed a win on
both, so **`full` stays**. Both forecast about two points too many, as `full` also did over the whole of 2023-24.

## Player ratings

Points per 100 possessions, on 62,435 possessions from 374 games, with the lineups that really played. Lower is better.

| Rating | RMSE | Against no player ratings |
| --- | ---: | --- |
| **BIL-Joint** | 119.959 | −0.131 [−0.173, −0.088] |
| SportsDataverse current impact | 119.976 | −0.114 [−0.158, −0.070] |
| v10, without outside ratings | 119.981 | −0.109 [−0.160, −0.059] |
| v10's xRAPM alone | 119.983 | −0.107 [−0.155, −0.058] |

- **BIL-Joint beat reduced v10 by 0.022 [0.002, 0.048].** Over 2022-23 to 2026-27 the difference is unclear (+0.002 [−0.002, +0.006]), and v10 was
  better in 2025-26. The outside ratings v10 lost may explain part of this season's gap.
- **Ratings are not jumpier than usual.** BIL-Joint's ratings on December 21 correlate 0.959 with last season's final ones, against 0.943 to 0.954 in four earlier seasons.

## Against betting lines

Run after the choice and unable to change it. RMSE minus the line's, in points; positive means the line was better.

| Season to December 21 | `joint_context` − open | `joint_context` − close |
| --- | ---: | ---: |
| 2018-19 | −0.072 | +0.051 |
| 2019-20 | −0.059 | +0.046 |
| 2021-22 | −0.471 | −0.150 |
| 2022-23 | −0.113 | −0.051 |
| 2024-25 | −0.418 | −0.041 |
| 2025-26 | −0.402 | −0.168 |
| **2026-27** | **+0.007 [−0.294, +0.282]** | **+0.175 [−0.055, +0.396]** |

- **The recent edge over the line did not repeat.** Both gaps are the worst of the seven. Over all 7,691 earlier games with lines the gaps were
  −0.218 and −0.005, which this season's wide intervals include, so chance could explain it. The intervals exclude the best earlier seasons, though.
  Earlier seasons were also used, directly or not, to build these models, which makes 2026-27 the fairer test. 2023-24 has too few early lines to compare.
- **Lines still moved toward the model:** 1.16 points on average [0.95, 1.38] where the two disagreed, and 78% of moved games. The stored
  lines have no times, and later injury news helps both, so this does not show the model knew first.
- No betting value is claimed.

## Limits

- Ten weeks are few clusters, and many comparisons were made. Intervals this short of clusters tend to be too narrow.
- The games were finished before the forecasts were made. Inputs were cut off by date, but this is not a live test. #865 supplies that.
- T−30 reports come from an archive. Live captures arrive hourly, so live forecasts will sometimes use older news.
- One game with no designated home team is left out. 60 of 434 games have no usable possessions; the ratings do without them.
- This season has now been looked at. It cannot serve again as unseen data for these models.

## What follows

1. #865 runs `joint_context`, with `joint` and `v10` as shadows, and the `full` totals head.
2. M13 dashboards read BIL-Joint ratings, which `joint_context` shares.
3. A prospective claim still needs forecasts sealed before tip-off, and the rest of [#790's gate](m12-heads-readiness.md#gates-before-a-product-slice): at least eight weeks, 300 games and 95% of the schedule.
4. `pure` is worth keeping as a reference. Choosing it now would be picking the winner after seeing the score.
