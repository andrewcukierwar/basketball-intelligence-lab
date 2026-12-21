# Independent Frontier 2.0 ensemble (#779)

`retrospective_exposed`, `prospective_claim: false`. Members are the walk-forward margins of
the ten selected outputs in [m12-frontier-plus.md](m12-frontier-plus.md). No BIL rating and
no market input enters a member. Blends are refit weekly on matured games. Full record:
[m12-frontier-ensemble.json](m12-frontier-ensemble.json). Code:
`bil.evaluation.m12_frontier_ensemble`.

## Locked ensemble

Development picks **`all10_ridge`** among the all-ten blends.

| Blend | Development RMSE |
| --- | ---: |
| all10_context | 13.0664 |
| all10_equal | 13.0739 |
| all10_family_balanced | 13.0835 |
| all10_ridge | 13.0581 |
| all10_stacking | 13.0706 |
| core6_context | 13.0536 |
| core6_equal | 13.0392 |
| core6_family_balanced | 13.0608 |
| core6_ridge | 13.0476 |
| core6_stacking | 13.0390 |

The best Core6 blend (`core6_stacking`) scores lower on development than any all-ten
blend. The issue asks for the final set after all ten decisions, so the all-ten blend is
locked and Core6 is reported beside it.

## Stress (3,680 games)

| Model | RMSE | Gold | Silver | MAE | Log loss | Calibration slope |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Frontier 2.0 ensemble | 13.7547 | 13.6480 | 13.9662 | 10.7482 | 0.5838 | 1.151 |
| Core6 blend | 13.7892 | 13.6648 | 14.0354 | 10.7752 | 0.5859 | 1.198 |
| Ten, common head | 13.7756 | 13.6704 | 13.9842 | 10.7726 | 0.5839 | 1.063 |
| Ten, frozen heads, v6 minutes | 13.8526 | 13.7276 | 14.0997 | 10.8150 | 0.5890 | 1.227 |
| Original frozen Ten | 14.0959 | 13.9345 | 14.4140 | 11.0049 | 0.5987 | 1.167 |
| v10 (reference) | 13.7058 | 13.5950 | 13.9253 | 10.7055 | 0.5808 | 1.042 |

| Contrast | RMSE difference [95% week interval] |
| --- | --- |
| ensemble − core6 | -0.035 [-0.053, -0.017] |
| ensemble − ten | -0.341 [-0.463, -0.226] |
| ensemble − ten common | -0.021 [-0.056, +0.013] |
| ensemble − ten v6 | -0.098 [-0.166, -0.028] |
| ensemble − v10 | +0.049 [+0.006, +0.091] |

Full and common support are the same: every member covers every game, with no fallback.

## Complementarity

Member residual correlations range from 0.981 to 0.999. Removing one family
from the equal blend changes RMSE as follows (positive means the family helped):

| Family | Development | Stress |
| --- | ---: | ---: |
| arc | +0.0031 | -0.0002 |
| bpm | -0.0078 | +0.0099 |
| darko | +0.0074 | +0.0001 |
| ei | +0.0044 | -0.0042 |
| epm | +0.0048 | -0.0032 |
| lebron | -0.0054 | +0.0001 |
| openrapm | +0.0008 | +0.0036 |
| pipm | -0.0159 | -0.0071 |
| pulse | +0.0067 | +0.0016 |
| xpm | +0.0115 | +0.0066 |

Final weights (weekly standard deviation): arc 0.040 (0.042), bpm 0.270 (0.111), darko 0.168 (0.041), ei -0.054 (0.051), epm 0.015 (0.035), lebron -0.029 (0.027), openrapm 0.120 (0.033), pipm -0.133 (0.048), pulse 0.196 (0.021), xpm 0.456 (0.082).

## Decision

Retain the locked blend as the independent Frontier 2.0 research comparator. Its gain over
the common-head Ten is small; most of the gain over the original Ten comes from minutes and
context (see [m12-frontier-replay-v6.md](m12-frontier-replay-v6.md)). It does not reach v10.
Nothing is enrolled or promoted.
