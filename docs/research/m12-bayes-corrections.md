# Bayesian corrections to v10 from lines, results, or both (#786)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** One run of the [protocol](m12-bayes-corrections-protocol.md)
merged in #852, unchanged since. Private odds; aggregates only. Nothing here changes Pure, Frontier, v10 or the trial.

## Answer

**Both tests fail.** There is no evidence that earlier closing lines improve v10's next forecast beyond what earlier results give, or that
the two together improve v10. The measured differences are about a hundredth of a point or less.

| Test, 2021-22 and 2022-23 (2,460 games) | RMSE change | 95% interval | Log loss change | Pass |
| --- | ---: | ---: | ---: | --- |
| Main: `joint` minus `results` | −0.001 | [−0.015, +0.014] | −0.0004 | No |
| `joint` minus v10 | +0.011 | [−0.005, +0.028] | +0.0006 | No |

## All arms

| Arm | Deciding RMSE | Log loss | Later RMSE (3,680 games) | Log loss | Later minus v10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| v10 | 12.953 | 0.6080 | 13.706 | 0.5808 | |
| `results` | 12.965 | 0.6091 | 13.691 | 0.5804 | −0.015 [−0.026, −0.005] |
| `market` | 12.958 | 0.6080 | 13.686 | 0.5798 | −0.020 [−0.031, −0.009] |
| `joint` | 12.964 | 0.6086 | 13.686 | 0.5800 | −0.020 [−0.032, −0.008] |

**In later seasons every correction helps a little**, mostly in 2024-25 and 2025-26. That does not change the verdict. The seasons were reported only, the gain
is about 0.02 points, and results alone supply most of it: `joint` minus `results` is −0.005 [−0.014, +0.004]. It
also may not be used to justify a change to Pure (ADR-0093).

## Why so little

- The filter finds almost nothing to correct. Weekly choices mostly settle on small lasting leans (0.25 or 0.75 points) with the longest half-life, and a typical correction is 0.3 to 0.4 points.
- Corrections are not reliably sized. The slope of v10's real miss on the correction should be 1. It is −0.5 for `joint` in the deciding seasons and
  +2.1 later. The sign even changes.
- [#785](m12-implied-ratings.md) found that v10's gaps to the market last. This study finds that earlier gaps say little about where v10 will miss.

Stated ranges held in the deciding seasons (81% and 95% of misses inside the 80% and 95% ranges) and were slightly narrow later (79% and
93%).

## Sensitivity

`joint` minus `results`, with one change at a time. No interval lies wholly below zero in either period.

| Change | Deciding | Later |
| --- | ---: | ---: |
| None | −0.001 | −0.005 |
| Surprise correlation 0 | −0.003 | −0.006 |
| Surprise correlation 0.2 | −0.001 | −0.004 |
| Line noise 1 point | −0.008 | −0.009 |
| Line noise 4 points | −0.002 | −0.011 |
| No home bias | −0.000 | −0.005 |
| No roster reset | −0.002 | −0.004 |
| One in five lines missing | −0.002 | −0.004 |
| Half-life 10 days | −0.001 | −0.005 |
| Half-life 90 days | −0.001 | −0.005 |

Games with big lineup news (247 and 349) and games with many new players (98 and 152) are too few to
settle anything: `joint` minus `results` ranges from −0.024 to +0.066 and every interval includes zero.

## Limits

- 2021-22 has no earlier v10 forecasts to learn from, so its first 200 games use the smallest setting.
- Noise levels and the shared correlation were fixed in advance rather than learned.
- All history is retrospective, and the archive cannot show whether a publisher corrected an old line.

## What follows

All arms go to #788 unchanged. #787 tests a different route: regressions on rolling gaps and context.
