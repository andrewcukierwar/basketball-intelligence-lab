# Ten Plus families (#769-#778)

> **Superseded on 2026-12-21** by [m12-plus-v2.md](m12-plus-v2.md) (ADR-0091). Kept as the record of the first delivery.

`retrospective_exposed`, `prospective_claim: false`. Protocol and the variant addendum:
[m12-frontier-protocol.md](m12-frontier-protocol.md). Full scorecards:
[m12-frontier-plus.json](m12-frontier-plus.json). Code: `bil.models.m12_plus`,
`bil.evaluation.m12_plus_eval`. No market input. Replicas are unchanged.

## Decision

9 of ten families advance their Plus variant on development; EPM+ retains the replica.
Listed by combined stress RMSE of the selected output, common game head:

| Rank | Family | Selected | Dev RMSE, replica → Plus | Stress RMSE, replica → Plus | Stress difference [95% week interval] | Decision |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | xPM+ (#770) | feature history | 13.100 → 13.040 | 13.812 → 13.789 | -0.023 [-0.055, +0.007] | advance plus |
| 2 | BPM+ (#776) | update interactions | 13.283 → 13.249 | 13.811 → 13.796 | -0.014 [-0.031, +0.001] | advance plus |
| 3 | PULSE+ (#774) | responsive | 13.093 → 13.062 | 13.881 → 13.805 | -0.076 [-0.114, -0.037] | advance plus |
| 4 | DARKO+ (#771) | role transition | 13.078 → 13.051 | 13.897 → 13.816 | -0.081 [-0.116, -0.046] | advance plus |
| 5 | OpenRAPM+ (#772) | temporal weight | 13.235 → 13.139 | 13.890 → 13.833 | -0.058 [-0.087, -0.031] | advance plus |
| 6 | ARC+ (#778) | calibrated update | 13.120 → 13.106 | 13.893 → 13.839 | -0.054 [-0.080, -0.028] | advance plus |
| 7 | EPM+ (#769) | replica | 13.073 → 13.073 | 13.858 → 13.858 | +0.000 [+0.000, +0.000] | retain replica |
| 8 | EI+ (#773) | recency 90 | 13.104 → 13.081 | 13.924 → 13.867 | -0.057 [-0.078, -0.035] | advance plus |
| 9 | LEBRON+ (#775) | replacement | 13.325 → 13.236 | 13.943 → 13.894 | -0.050 [-0.076, -0.024] | advance plus |
| 10 | PIPM+ (#777) | recency | 13.558 → 13.468 | 14.013 → 13.946 | -0.067 [-0.085, -0.050] | advance plus |

Gaps between families are small. These are exposed, correlated models and the order is not
established.

## By season, calibration, diversity and cost

| Family | 2023-24 | 2024-25 | 2025-26 | Log loss | Calibration slope | Residual corr. with Ten (2021-26) | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| xPM+ | 13.726 | 13.628 | 14.011 | 0.5845 | 1.049 | 0.994 | 55 |
| BPM+ | 13.672 | 13.665 | 14.048 | 0.5840 | 1.072 | 0.988 | 41 |
| PULSE+ | 13.701 | 13.643 | 14.068 | 0.5846 | 1.061 | 0.993 | 39 |
| DARKO+ | 13.730 | 13.641 | 14.074 | 0.5861 | 1.061 | 0.994 | 66 |
| OpenRAPM+ | 13.719 | 13.712 | 14.064 | 0.5858 | 1.062 | 0.996 | 64 |
| ARC+ | 13.738 | 13.665 | 14.110 | 0.5870 | 1.031 | 0.990 | 60 |
| EPM+ | 13.717 | 13.706 | 14.148 | 0.5885 | 1.043 | 0.995 | 55 |
| EI+ | 13.744 | 13.710 | 14.144 | 0.5885 | 1.052 | 0.994 | 82 |
| LEBRON+ | 13.739 | 13.740 | 14.198 | 0.5890 | 1.056 | 0.990 | 54 |
| PIPM+ | 13.821 | 13.774 | 14.238 | 0.5912 | 1.044 | 0.981 | 83 |

## Player scorecard (2022-23 to 2025-26 possessions, actual lineups)

Differences are Plus minus replica possession RMSE; negative is better.

| Family | All, replica → Plus | All [95% week interval] | 2+ rookies | 5+ moved | 3+ role change | 2+ aged 33+ | New lineup | Stability |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| xPM+ | 119.189 → 119.190 | +0.0007 [-0.0017, +0.0032] | -0.0003 | +0.0023 | -0.0061 | +0.0040 | -0.0008 | 0.85 → 0.85 |
| BPM+ | 119.215 → 119.213 | -0.0026 [-0.0046, -0.0005] | -0.0111 | +0.0005 | -0.0063 | +0.0011 | -0.0045 | 0.79 → 0.78 |
| PULSE+ | 119.199 → 119.196 | -0.0032 [-0.0058, -0.0006] | -0.0040 | +0.0032 | -0.0052 | -0.0009 | -0.0039 | 0.91 → 0.80 |
| DARKO+ | 119.188 → 119.185 | -0.0032 [-0.0057, -0.0006] | -0.0047 | +0.0021 | -0.0020 | -0.0016 | -0.0043 | 0.87 → 0.77 |
| OpenRAPM+ | 119.201 → 119.193 | -0.0080 [-0.0100, -0.0059] | -0.0120 | -0.0115 | -0.0061 | -0.0065 | -0.0090 | 0.71 → 0.72 |
| ARC+ | 119.201 → 119.203 | +0.0020 [-0.0002, +0.0044] | +0.0038 | +0.0086 | -0.0017 | +0.0021 | -0.0004 | 0.92 → 0.85 |
| EPM+ | 119.196 → 119.196 | +0.0000 [+0.0000, +0.0000] | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | 0.85 → 0.85 |
| EI+ | 119.208 → 119.203 | -0.0042 [-0.0058, -0.0025] | -0.0063 | -0.0017 | -0.0057 | -0.0022 | -0.0050 | 0.85 → 0.82 |
| LEBRON+ | 119.214 → 119.207 | -0.0066 [-0.0085, -0.0049] | -0.0075 | -0.0022 | -0.0069 | -0.0040 | -0.0060 | 0.76 → 0.74 |
| PIPM+ | 119.220 → 119.213 | -0.0077 [-0.0094, -0.0060] | -0.0116 | -0.0075 | -0.0038 | -0.0055 | -0.0080 | 0.76 → 0.76 |

## Every amended variant (development RMSE)

| Family | Results |
| --- | --- |
| EPM+ | asymmetric od 13.089; replica 13.073; skill prior 13.079; tracking prior 13.078; update 13.081 |
| xPM+ | feature history 13.040; luck nonlinear 13.122; luck target 13.122; nonlinear 13.062; replica 13.100 |
| DARKO+ | aging 13.060; aging role 13.061; long history 13.056; replica 13.078; role transition 13.051 |
| OpenRAPM+ | adaptive shrinkage 13.204; luck target 13.226; replica 13.235; team hierarchy 13.207; temporal weight 13.139 |
| EI+ | box information 13.101; recency 365 13.090; recency 90 13.081; replica 13.104; update box 13.081 |
| PULSE+ | long run prior 13.159; post trade reset 13.072; replica 13.093; responsive 13.062; role detection 13.068 |
| LEBRON+ | lineup context 13.279; luck target 13.315; replacement 13.236; replica 13.325; role prior 13.250 |
| BPM+ | refit box 13.280; refit interactions 13.281; replica 13.283; update 13.250; update interactions 13.249 |
| PIPM+ | luck recency 13.510; luck target 13.549; possession prior 13.519; recency 13.468; replica 13.558 |
| ARC+ | calibrated 13.112; calibrated update 13.106; extended history 13.110; replica 13.120; update 13.117 |

Intervals are nominal and ignore the search.

## The original prespecification (4,000 update penalty)

The penalty changed after EPM's first run, and the check that motivated the change included
stress seasons. **So the amended results above are not an isolated test of the update
mechanism, and EPM had eight variants rather than four.** The unamended forty-variant search
was therefore run for all ten families at the original commit, so both outcomes are on record
([m12-frontier-plus-original-4000.json](m12-frontier-plus-original-4000.json)):

| Family | Selected | Dev RMSE, replica → Plus | Stress RMSE, replica → Plus | Stress difference [95% week interval] |
| --- | --- | --- | --- | --- |
| EPM+ | replica | 13.073 → 13.073 | 13.858 → 13.858 | +0.000 [+0.000, +0.000] |
| xPM+ | replica | 13.100 → 13.100 | 13.812 → 13.812 | +0.000 [+0.000, +0.000] |
| DARKO+ | long history | 13.078 → 13.064 | 13.897 → 13.820 | -0.077 [-0.115, -0.041] |
| OpenRAPM+ | temporal weight | 13.235 → 13.107 | 13.890 → 13.813 | -0.077 [-0.133, -0.024] |
| EI+ | recency 365 | 13.104 → 13.093 | 13.924 → 13.854 | -0.070 [-0.104, -0.037] |
| PULSE+ | replica | 13.093 → 13.093 | 13.881 → 13.881 | +0.000 [+0.000, +0.000] |
| LEBRON+ | replacement | 13.325 → 13.227 | 13.943 → 13.884 | -0.060 [-0.110, -0.012] |
| BPM+ | update interactions | 13.283 → 13.239 | 13.811 → 13.803 | -0.008 [-0.044, +0.027] |
| PIPM+ | recency | 13.558 → 13.399 | 14.013 → 13.901 | -0.112 [-0.150, -0.075] |
| ARC+ | calibrated | 13.120 → 13.112 | 13.893 → 13.893 | +0.000 [-0.007, +0.008] |

Trials in total: 40 original plus 40 amended. The EPM runs that triggered the change are the
EPM rows of the original search.

## Limits and unsupported items

- The "Plus" layer is one shared Bayesian update and prior-transform toolkit with each
  replica as its prior. It does not rebuild any replica's own estimator, so improved
  Estimated Skills (EPM+), new possession targets beyond the luck adjustment (xPM+), an era
  refit against BPM 2.0 (BPM+) and ARC input ablations (ARC+) are **not** tested as the
  issues phrase them.
- Data-only refresh is not applicable: the frozen exports already use data to each origin.
- Coordination with #224/#240/#283 (Estimated Skills context) was not attempted.
- Feature-prior variants are zero in 2021-22, so development judged them mostly on 2022-23.
- Cold starts keep the replica's cold value; a player with possessions but no replica rating
  starts from it.
- Player-level differences are far smaller than game-level ones and the two need not agree.
