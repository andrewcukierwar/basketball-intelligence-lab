# Learned minutes for v10 (#835)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
[Protocol](m12-expected-minutes-protocol.md), committed before scoring.

**Answer: better minutes, but not better margins.** Learning minutes from past rotations and absences beats v10's projection in every
season. There is no clear gain in the margin forecast at either cutoff, so **v10 stays**.

## Margins

RMSE. Only the choosing seasons could select an arm, and that needed a 99% interval below zero. Intervals shown are 95%.

| Injury reports up to | Minutes | 2018-19 to 2022-23 | Against v10's minutes | 2023-24 to 2025-26 | Against v10's minutes |
| --- | --- | ---: | --- | ---: | --- |
| 24 hours | `base` | 13.153 |  | 13.863 |  |
| 24 hours | `linear` | 13.157 | +0.004 [−0.020, +0.027] | 13.856 | −0.007 [−0.041, +0.027] |
| 24 hours | `trees` | 13.149 | −0.004 [−0.029, +0.021] | 13.854 | −0.009 [−0.048, +0.031] |
| 30 minutes | `base` | 13.055 |  | 13.706 |  |
| 30 minutes | `linear` | 13.064 | +0.009 [−0.006, +0.025] | 13.702 | −0.004 [−0.022, +0.014] |
| 30 minutes | `trees` | 13.063 | +0.009 [−0.007, +0.024] | 13.701 | −0.005 [−0.026, +0.016] |

## Minutes

RMSE over every player v10 gives minutes to, counting zero for those who did not play.

| Season | 24 h: v10 | linear | trees | 30 min: v10 | linear | trees |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2018-19 | 8.58 | 8.08 | 8.04 | 7.88 | 7.64 | 7.62 |
| 2019-20 | 8.57 | 7.95 | 7.75 | 7.31 | 7.13 | 6.98 |
| 2020-21 | 9.00 | 8.26 | 8.06 | 7.35 | 7.10 | 6.94 |
| 2021-22 | 8.96 | 8.41 | 8.16 | 7.20 | 6.86 | 6.73 |
| 2022-23 | 8.93 | 8.47 | 8.19 | 7.05 | 6.79 | 6.60 |
| 2023-24 | 8.41 | 7.98 | 7.74 | 6.74 | 6.49 | 6.35 |
| 2024-25 | 8.80 | 8.40 | 8.15 | 6.92 | 6.67 | 6.49 |
| 2025-26 | 8.57 | 8.19 | 7.94 | 6.87 | 6.58 | 6.42 |

- `trees` is best in every season at both cutoffs. Its error is 6–11% below v10's at 24 hours and 3–7% below at 30 minutes.
- **Why margins do not follow is not tested.** A likely reason (**Inferred**) is that moving minutes between teammates with similar
  ratings barely changes the team's total. #782 also found little margin value in knowing who really played.

## Against the opening line, 24-hour runs on rested games

| Minutes | 2018-19 to 2022-23 | Later |
| --- | --- | --- |
| `base` | −0.085 [−0.172, −0.001] | −0.116 [−0.258, +0.039] |
| `linear` | −0.065 [−0.151, +0.020] | −0.100 [−0.237, +0.043] |
| `trees` | −0.076 [−0.161, +0.008] | −0.106 [−0.241, +0.038] |

No better than #833's run, with the same limits: no opening line has a posting time.

## Limits

- All these seasons had been seen before in this project. With #831 and #781/#782, 38 changes have now been tried on v10 and none kept.
- Only players v10 already gives minutes to are corrected. Nobody is added.
- At 24 hours, a team on a back-to-back still uses last night's box score.
- Minutes error has no interval here. The claim rests on every season agreeing.

## Next

Player stat lines depend on minutes directly, so this is worth testing there (#792).

## Reproduce

`python -m bil.evaluation.m12_expected_minutes forecast --lead 30` and `--lead 1440`, about four minutes each side by side, then `score`. The base
runs must match #833 to 1e-9 or scoring stops.
