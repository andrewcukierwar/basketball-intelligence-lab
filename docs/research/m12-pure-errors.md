# v10 error audit and four corrections (#782)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
**Decision: keep v10.** None of the four corrections improved development. Nothing is promoted.

Code: `src/bil/evaluation/m12_pure_errors.py`. No market input is used.

## Is 2024-25 a weak season for v10?

Nothing here points to one. Its error is higher than on development, but so was the spread of margins, and v10
explained more of that spread. That does not say why the error rose, and there is no matched control season to rule
out some decline.

| Season | Games | RMSE | Spread of actual margins | Variance explained | Bias |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2021-22 | 1,230 | 13.452 | 15.31 | 22.8% | +0.61 |
| 2022-23 | 1,230 | 12.435 | 13.66 | 17.2% | −0.27 |
| 2023-24 | 1,230 | 13.601 | 15.64 | 24.3% | −0.08 |
| 2024-25 | 1,225 | 13.589 | 15.83 | 26.3% | +0.29 |
| 2025-26 | 1,225 | 13.925 | 16.43 | 28.1% | +0.26 |

The largest 1% of errors make up 9–10% of squared error in every season, so a few games do not
explain any one of them. The five games missing from each of the last two seasons are not in the
common panel.

## Where the errors are

These cuts describe results on seasons already seen. They were not used to choose anything.
Bias is forecast minus actual home margin.

| Slice | Stress games | Stress RMSE | Bias | Variance explained |
| --- | ---: | ---: | ---: | ---: |
| All | 3,680 | 13.706 | | |
| October | 205 | 13.14 | +0.45 | 15.2% |
| November | 658 | 12.70 | −0.45 | 24.9% |
| December | 591 | 13.73 | +0.35 | 22.9% |
| January | 687 | 14.60 | +0.05 | 17.7% |
| February | 516 | 14.24 | +0.80 | 25.1% |
| March | 707 | 13.62 | +0.09 | 32.4% |
| April | 316 | 13.32 | +0.16 | 42.8% |
| Fewest absent minutes (lowest third) | 1,208 | 13.89 | +0.23 | 19.4% |
| Most absent minutes (highest third) | 1,260 | 13.63 | +0.78 | 33.2% |
| Two or more uncertain rotation players | 131 | 13.27 | +1.94 | 8.8% |
| Either team on a back-to-back | 1,115 | 14.04 | +0.57 | 26.1% |
| Unequal recent schedule load | 1,258 | 13.73 | +0.30 | 28.1% |
| Changed teammates (trades and signings) | 444 | 13.16 | +0.17 | 28.0% |
| Coach changed during the season | 1,203 | 13.52 | +0.25 | 21.9% |
| Coach's first 30 days | 112 | 13.18 | −0.63 | 21.4% |
| An eliminated team | 285 | 13.08 | +0.72 | 54.0% |
| No usable injury report | 59 | 15.28 | +0.27 | 32.5% |

- January and February are the hardest months on stress. On development they were not
  (12.83 and 12.67), so this is not a stable pattern.
- Games with trades, coach changes or eliminated teams do not show higher error than the average game. The slices
  overlap and are not matched, so this does not show that such events are harmless.
- The uncertain-player bias changes sign between development (−2.23, 132 games) and stress
  (+1.94, 131 games), so there is nothing consistent to correct.
- **Data gaps:** 1–3% of games have no usable T−30 report. No game lacks schedule context or a
  coach row.

## Do listed players play?

Share of players with each T−30 status who then played:

| Status | 2021-22 | 2022-23 | 2023-24 | 2024-25 | 2025-26 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Available | 84% | 84% | 83% | 86% | 87% |
| Probable | 97% | 95% | 89% | 90% | 94% |
| Questionable | 60% | 57% | 59% | 55% | 55% |
| Doubtful | 2% | 0% | 0% | 3% | 0% |
| Out | 0% | 0% | 0% | 0% | 0% |

By T−30 few players are still questionable: 83 listings in all of 2025-26. "Available" players who
did not play may be coach's decisions; this table does not separate those from late scratches.

## Four corrections

Each is a ridge adjustment to the v10 margin, refit weekly on earlier games only. Its own inputs stop at the week's
first game day, apart from the T−30 report and v10's projected minutes. Those minutes are part of frozen v10 and use
games finished before the game day. These are four of
the eight BIL Pure changes allowed; #781 holds the other four.

| Arm | What it adds | Development | Against v10 | Stress | Against v10 |
| --- | --- | ---: | --- | ---: | --- |
| v10 | | 12.9532 | | 13.7058 | |
| `availability` | projected minutes of uncertain players | 12.9556 | +0.002 [−0.005, +0.009] | 13.7063 | +0.000 [−0.001, +0.002] |
| `lineup` | last starters now out, starter continuity, bench share, rotation size, minutes restrictions | 12.9659 | +0.013 [+0.002, +0.027] | 13.7040 | −0.002 [−0.005, +0.002] |
| `roles` | creation, spacing, rim protection, switching, bench scoring | 12.9615 | +0.008 [−0.013, +0.027] | 13.7071 | +0.001 [−0.003, +0.006] |
| `interactions` | `roles` plus five role products | 12.9728 | +0.020 [−0.014, +0.055] | 13.7051 | −0.001 [−0.008, +0.006] |
| `oracle` (not a candidate) | who actually played | 12.9592 | +0.006 [−0.013, +0.024] | 13.7046 | −0.001 [−0.004, +0.001] |

- Interactions did not beat the additive `roles` control on development, +0.011 [−0.010, +0.036].
- On 2024-25 alone, no arm moves RMSE by more than 0.003.
- Knowing who actually played, used in this simple form, adds nothing measurable. That does not
  rule out value from rebuilding minutes with confirmed lineups, which this test did not do.

## Correction after review

An independent review found that the first version let the corrections see games from earlier in the same week, and
read minutes restrictions from reports other than the one the forecast uses. Both are fixed and covered by tests, and
the tables above are the rerun. No decision changed. The corrected arms count as the same four changes.

## Limits

- One `lineup` correction reaches 15.6 points in a single game, so that arm is unstable for rare inputs.

- Starter status is inferred from the last game's starters and the T−30 report. No confirmed lineup
  is used, and no T−15 forecast was built. That would need its own clock and data.
- Roles are box-score proxies: assists, threes, blocks, steals and bench points per 36 minutes.
- Minutes restrictions come from two phrases in the report's reason text and miss unreported limits.
- Injury effects on minutes are already in v10's projected minutes. These tests measure what is left.

Predictions SHA-256 `121bfb2ccb72fde0bd28c031528b33ad2e10702d296dae66c17a73afeb243fba`.
