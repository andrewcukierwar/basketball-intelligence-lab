# Which history should the M12 v2 prior use? (#699)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
[Protocol](m12-prior-history-protocol.md), written before scoring. Nothing live, enrolled or in v10 changes.

**Answer: a different split of the seasons works better.** Letting on-court data start three seasons back instead of two, so the
prior stops at Y−4 instead of Y−3, lowers error in all three periods. So does trusting small samples a little less.
The two halves of that split move together, so this does not say which one matters.

Change in possession MSE against #684's `A3_h730`. Negative is better.

| Arm | Choosing, 2014-15 to 2020-21 | Confirming, 2021-22 and 2022-23 | Reported, 2023-24 to 2025-26 |
| --- | --- | --- | --- |
| Prior: last 1 season | +0.23 [−0.10, +0.56] | +0.09 [−0.43, +0.62] | −0.33 [−0.74, +0.06] |
| Prior: last 3 | +0.04 [−0.11, +0.19] | +0.02 [−0.34, +0.40] | −0.28 [−0.54, −0.03] |
| Prior: last 6 | +0.06 [−0.02, +0.15] | −0.20 [−0.41, −0.00] | −0.30 [−0.52, −0.09] |
| Era half-life 3 | +0.03 [+0.00, +0.06] | +0.05 [−0.01, +0.12] | +0.01 [−0.04, +0.06] |
| No era weighting | −0.03 [−0.06, +0.00] | −0.05 [−0.12, +0.02] | −0.01 [−0.06, +0.05] |
| Prior weight 250 | +0.06 [+0.04, +0.07] | +0.08 [+0.05, +0.11] | +0.06 [+0.04, +0.08] |
| **Prior weight 4000** | **−0.07 [−0.09, −0.05]** | −0.08 [−0.11, −0.04] | −0.06 [−0.09, −0.04] |
| Residual from Y−1 | +1.35 [+0.88, +1.82] | +1.22 [+0.52, +1.93] | +1.13 [+0.34, +1.95], two seasons |
| **Residual from Y−3** | **−0.69 [−0.95, −0.43]** | −0.86 [−1.22, −0.51] | −0.61 [−0.97, −0.26] |
| **Both winners** | −0.74 [−1.00, −0.48] | **−0.96 [−1.32, −0.60]** | −0.67 [−1.03, −0.31] |

Bold marks the choice and its test. Season targets stop at 2022-23, so `Residual from Y−1` cannot be fitted for 2025-26.

## The issue's questions

- **Does era weighting overweight distant seasons?** No. Faster decay is no better, and dropping the weighting changes almost nothing.
- **Is a shorter prior better?** Not on the choosing seasons. The last six seasons did better from 2021-22 on, but that was seen
  after the choice.
- **Does the prior under-shrink?** Slightly. `W` = 4000 helps every period by less than 0.1.
- **Why did `A1` lose to `A0`?** Still open. Giving `A1` v1's exact seasons did not recover `A0`'s advantage: +0.37 [−0.24, +0.99]
  against `A1` itself. `A0` also uses a different feature provider, which was not tested.
- **Season openings** gain most: −1.34 while choosing and −1.39 when confirming. The later gain of −0.58 is not clear.
  These are possession MSE over 30 days, not the K0 RMSE quoted in the issue.

## What it is worth

Possession MSE is about 13,950, so 0.96 is a 0.007% cut. It is steady but small. For scale, #684's context and decay step was worth
29.6. v10 gives #684's ratings no direct weight, and its own xRAPM already reads six seasons.

**Recommendation:** any later version of #684's model should start residuals at Y−3 with `W` = 4000. The enrolled config `fed5edd0…` stays
frozen. Earlier starts than Y−3 were not tried. The Kalman step was not rerun on top.

## Reproduce

`python -m bil.evaluation.m12_prior_history score --panel … --issue-684 … --output …`, then the same with `--combined`, then
`choose --output …`. About 80 seconds a season on one core. Seasons can run side by side at about 4 GB each.
