# BIL xRAPM-Pure: v10 without outside ratings (#859)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** model, **Experimental** result. These seasons have been studied many times in this
project. [Protocol](m12-xrapm-pure-protocol.md), fixed before Stress. Sealed records: [DEV](m12-xrapm-pure-dev.json), [Stress](m12-xrapm-pure-stress.json),
[closing line](m12-xrapm-pure-close.json).

## Result

**v10 can drop all of its outside ratings with no detectable loss on the Stress seasons.** This is not proof that the two are equal. The model `xrapm4_kalman` uses v10's xRAPM for two thirds of its rating and a new
possession Kalman filter for the other third. It reads no Core6 and no SportsDataverse (SDV) ratings.

| Margin RMSE, lower is better | v10 | xRAPM-Pure | Difference [95% interval] |
| --- | ---: | ---: | ---: |
| DEV, 2021-22 and 2022-23 | 12.953 | 12.976 | +0.023 [−0.005, +0.052] |
| **Stress, 2023-24 to 2025-26** | 13.706 | 13.690 | **−0.016 [−0.035, +0.004]** |
| Gold, 2023-24 and 2024-25 | 13.595 | 13.597 | +0.002 [−0.020, +0.023] |
| Silver, 2025-26 | 13.925 | 13.876 | −0.049 [−0.083, −0.013] |
| All eight seasons from 2018-19 (worked out afterwards) | 13.310 | 13.313 | +0.002 [−0.010, +0.014] |

- **It did not beat v10.** The Stress interval includes zero, so the protocol's "beats v10" rule fails.
- **It missed the DEV target.** The issue asked for 12.9532 or better. It scored 12.976.
- **It passes the rule for running beside v10.** On Stress, win log loss is 0.5803 against v10's 0.5808.
- **Silver is one season.** Its interval excludes zero, but it was one of several periods and Gold shows nothing. Over eight seasons there is almost no difference.

## What the Kalman adds

| Stress RMSE | Difference [95% interval] |
| --- | ---: |
| xRAPM alone minus v10 | +0.006 [−0.019, +0.031] |
| xRAPM with the Kalman minus xRAPM alone | −0.022 [−0.038, −0.005] |

The Kalman helps xRAPM in each of the three Stress seasons and over the five seasons before them, though not on DEV (+0.000). In this
model it takes the place of both Core6 and SDV.

## Against the #723 controls, Stress

| Minus control | v10 | xRAPM-Pure |
| --- | ---: | ---: |
| `ten` | −0.390 | −0.406 |
| `ten_return` | −0.187 | −0.203 |
| `matched` | −0.189 | −0.205 |

xRAPM-Pure and v10 both pass all six #723 hurdles. xRAPM alone passes four, missing the size of gain over `ten_return` and `matched` on Gold.

## Closing line, diagnostic only

All 3,680 Stress games have a closing spread. The close scores 13.669.

| Minus the close | Difference [95% interval] |
| --- | ---: |
| v10 | +0.037 [−0.040, +0.116] |
| xRAPM-Pure | +0.022 [−0.058, +0.105] |

Neither is shown to be better or worse than the close. Silver leans toward xRAPM-Pure, −0.046 [−0.185, +0.095], which is noise at this size. The close can use
news after the forecasts' cutoff.

## Recommendation for 2026-27

**Run xRAPM-Pure beside v10, as a secondary comparison.** Keep v10 as the main model. This needs the maintainer's approval and changes nothing live today.

- **Why run it.** Its accuracy so far is similar, and it removes six rating pipelines and one outside ratings feed from weekly production.
- **What it can show.** The two models' forecasts differ by half a point on average and correlate at 0.996. One season should give an interval of about ±0.03 on
  their difference. That can catch a real failure. It cannot confirm a gain of 0.016.
- **What is missing.** The runner reads fixed files through 2025-26. Live use needs this season's possession panel and box scores each week, and a frozen copy of the
  code. v10 needs the same data.
- **Still from others:** raw data. Older injury reports in the minutes history come from SportsDataverse's archive. That is data, not a player rating.

## Checks

| Check | Result |
| --- | --- |
| v10 against its sealed forecasts | largest gap exactly 0 |
| DEV forecasts remade with three more seasons of data | largest change exactly 0 |
| Latest possession used before any forecast week | at least one day before that week's first game |
| Data folder with no Core6 or SDV ratings | used for DEV and Stress; the runner refuses any other |
| Independent review before Stress (GPT-6.3 Astra, medium effort, through Freehand) | blocked twice, then clear to score |

The review found a missed team change for players seen only on defense, and gaps in the seals. All were fixed before scoring. No DEV score moved at four decimals.

## Limits

- DEV was scored dozens of times here, and v10 was itself chosen on it. The protocol lists what was tried, including a leak found in an early version.
- #780 had already reported 13.707 on Stress for xRAPM with v10's side features, which include SDV. The self-contained xRAPM arm here scores 13.712. Only
  the Kalman's result is wholly new.
- A more complex weekly stacker looked slightly better over five seasons and was not scored on Stress. It would need new seasons for a fair test.
