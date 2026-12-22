# Independent Frontier 2.0 ensemble (#779)

> **Superseded on 2026-12-21** by [m12-frontier-ensemble-v2.md](m12-frontier-ensemble-v2.md) (ADR-0091). Kept as the record of the first delivery.

`retrospective_exposed`, `prospective_claim: false`. Members are the walk-forward margins of
the ten selected outputs in [m12-frontier-plus.md](m12-frontier-plus.md). No BIL rating and
no market input enters a member. Blends are refit weekly on matured games. Full record:
[m12-frontier-ensemble.json](m12-frontier-ensemble.json). Code:
`bil.evaluation.m12_frontier_ensemble`.

Each family's **development** forecasts use the variant that the development rule would have
chosen from games matured before that week; stress weeks use the choice made on all of
development. The member set was itself designed after the penalty amendment recorded in the
protocol.

## Locked ensemble

Development picks **`all10_ridge`** among the all-ten blends.

| Blend | Development RMSE |
| --- | ---: |
| all10_context | 13.0768 |
| all10_equal | 13.0800 |
| all10_family_balanced | 13.0920 |
| all10_ridge | 13.0696 |
| all10_stacking | 13.0771 |
| core6_context | 13.0632 |
| core6_equal | 13.0478 |
| core6_family_balanced | 13.0721 |
| core6_ridge | 13.0580 |
| core6_stacking | 13.0477 |

The best Core6 blend (`core6_stacking`) scores lower on development than any all-ten
blend. The issue asks for the final set after all ten decisions, so the all-ten blend is
locked and Core6 is reported beside it.

## Stress (3,680 games)

| Model | RMSE | Gold | Silver | MAE | Log loss | Calibration slope |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Frontier 2.0 ensemble | 13.7514 | 13.6442 | 13.9638 | 10.7446 | 0.5836 | 1.152 |
| Core6 blend | 13.7892 | 13.6647 | 14.0354 | 10.7752 | 0.5859 | 1.198 |
| Ten, common head | 13.7756 | 13.6704 | 13.9842 | 10.7726 | 0.5839 | 1.063 |
| Ten, frozen heads, v6 minutes | 13.8526 | 13.7276 | 14.0997 | 10.8150 | 0.5890 | 1.227 |
| Original frozen Ten | 14.0959 | 13.9345 | 14.4140 | 11.0049 | 0.5987 | 1.167 |
| v10 (reference) | 13.7058 | 13.5950 | 13.9253 | 10.7055 | 0.5808 | 1.042 |

| Contrast | RMSE difference [95% week interval] |
| --- | --- |
| ensemble − core6 | -0.038 [-0.056, -0.019] |
| ensemble − ten | -0.344 [-0.467, -0.229] |
| ensemble − ten common | -0.024 [-0.060, +0.010] |
| ensemble − ten v6 | -0.101 [-0.170, -0.031] |
| ensemble − v10 | +0.046 [+0.003, +0.087] |

Every member forecasts every game, so full and common support are the same. Fallbacks inside
a member's own inputs (cold ratings, report fallbacks) are not counted by this study.

## Complementarity

Member residual correlations range from 0.981 to 0.999. Removing one family
from the equal blend changes RMSE as follows (positive means the family helped):

| Family | Development | Stress |
| --- | ---: | ---: |
| arc | +0.0031 | -0.0002 |
| bpm | -0.0067 | +0.0099 |
| darko | +0.0070 | +0.0001 |
| ei | +0.0044 | -0.0042 |
| epm | +0.0037 | -0.0032 |
| lebron | -0.0047 | +0.0001 |
| openrapm | +0.0000 | +0.0036 |
| pipm | -0.0156 | -0.0071 |
| pulse | +0.0073 | +0.0016 |
| xpm | +0.0114 | +0.0066 |

Final weights (weekly standard deviation): arc 0.035 (0.043), bpm 0.282 (0.103), darko 0.160 (0.030), ei -0.042 (0.047), epm -0.029 (0.046), lebron -0.020 (0.026), openrapm 0.113 (0.033), pipm -0.133 (0.049), pulse 0.229 (0.025), xpm 0.456 (0.084).

## Decision

Retain the locked blend as the independent Frontier 2.0 research comparator. Its gain over
the common-head Ten is small; most of the gain over the original Ten comes from minutes and
context (see [m12-frontier-replay-v6.md](m12-frontier-replay-v6.md)). It does not reach v10.
Nothing is enrolled or promoted.
