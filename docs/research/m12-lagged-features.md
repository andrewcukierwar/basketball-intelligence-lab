# Regressions on past misses, past gaps and context (#787)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** One run of the [protocol](m12-lagged-features-protocol.md)
merged in #854, unchanged since. Private odds; aggregates only. Nothing here changes Pure, Frontier, v10 or the trial.

## Answer

**All four tests fail.** Past gaps to the closing line add at most a few thousandths of a point to past misses. Context and trees made forecasts
worse in the deciding seasons.

| Test, 2021-22 and 2022-23 (2,460 games) | RMSE change | 95% interval | Log loss change | Pass |
| --- | ---: | ---: | ---: | --- |
| Main: `both` minus `results` | −0.005 | [−0.017, +0.0004] | −0.0001 | No |
| `both` minus v10 | +0.001 | [−0.002, +0.004] | −0.0000 | No |
| `context` minus `both` | +0.009 | [+0.0004, +0.024] | +0.0005 | No |
| `trees` minus `context` | +0.008 | [−0.013, +0.031] | +0.0004 | No |

The main test missed narrowly, but the effect is tiny: both arms are slightly worse than v10, and `both` is only less so.

## All arms

| Arm | Deciding RMSE | Minus v10 | Later RMSE (3,680 games) | Minus v10 |
| --- | ---: | ---: | ---: | ---: |
| v10 | 12.953 | | 13.706 | |
| `results` | 12.960 | +0.006 | 13.700 | −0.006 |
| `gaps` | 12.956 | +0.002 | 13.696 | −0.010 |
| `both` | 12.954 | +0.001 | 13.696 | −0.009 |
| `context` | 12.964 | +0.010 | 13.695 | −0.011 |
| `trees` | 12.972 | +0.019 | 13.700 | −0.006 |

Later gains come almost entirely from 2025-26 (`both` −0.027). In 2023-24 and 2024-25 `both` is within 0.003 of v10. As in
[#786](m12-bayes-corrections.md), these seasons were reported only.

## Lasting disagreement or passing news?

| Inputs, against v10 | Deciding | Later |
| --- | ---: | ---: |
| Lasting averages only | +0.005 [−0.001, +0.015] | −0.018 [−0.030, −0.007] |
| Fresh news only | +0.009 [−0.002, +0.021] | +0.002 [−0.001, +0.004] |

Fresh swings help in neither period. Lasting ones help later but not in the deciding seasons.

## Does any situation matter?

Change in RMSE from **including** each group, against `context` without it. Below zero means the group helped.

| Group | Deciding | Later |
| --- | ---: | ---: |
| Roster | +0.0001 | −0.0000 |
| Role | +0.0009 | +0.0000 |
| Coach | −0.0000 | −0.0003 |
| Lineup news | +0.0020 | −0.0028 |
| Schedule | +0.0001 | +0.0001 |
| Volatility | +0.0088 | −0.0000 |
| Season stage | +0.0025 | +0.0018 |
| Fresh swings | +0.0030 | +0.0023 |

No group helped measurably in the deciding seasons. Lineup news helped slightly later [−0.005, −0.001], and coach by less than a thousandth. New-coach games number only 163
team-games, so that flag shrinks hard by design.

## Size of corrections

Slope is v10's real miss per point of correction: 1 is right-sized, 0 is useless, below 0 points the wrong way.

| Arm | Typical size, deciding | Slope | Typical size, later | Slope |
| --- | ---: | ---: | ---: | ---: |
| `results` | 0.18 | −2.3 | 0.17 | +3.1 |
| `gaps` | 0.22 | −0.4 | 0.23 | +3.0 |
| `both` | 0.07 | −3.0 | 0.25 | +2.6 |
| `context` | 0.25 | −1.7 | 0.25 | +2.8 |
| `trees` | 0.54 | −0.3 | 0.39 | +1.0 |

Corrections were tiny, pointed the wrong way in the deciding seasons and the right way later.

## Overfitting

Average squared error saved per game, in points squared. Negative means worse than v10.

| Arm | Training, deciding | New games, deciding | Training, later | New games, later |
| --- | ---: | ---: | ---: | ---: |
| `results` | +0.10 | −0.19 | +0.09 | +0.16 |
| `gaps` | +0.17 | −0.07 | +0.11 | +0.26 |
| `both` | +0.08 | −0.03 | +0.14 | +0.26 |
| `context` | +0.31 | −0.30 | +0.17 | +0.29 |
| `trees` | +1.37 | −0.54 | +0.82 | +0.16 |

Typical squared error is about 170, so all of these are small. Trees fit the past best and new games worst in the deciding seasons.

## Limits

- `results`, `both` and `context` used the heaviest penalty most weeks: they mostly chose to do nothing. A heavier penalty would only move them closer to v10.
- Uncertainty about tonight's lineup had no direct measure.
- All history is retrospective.

All arms go to [#788](m12-market-aware-decision.md) unchanged.
