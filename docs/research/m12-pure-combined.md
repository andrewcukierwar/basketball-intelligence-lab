# M12 Pure, enhanced Core6, Frontier and their combination (#781)

> **Superseded on 2026-12-21** by [the second run](m12-pure-combined-v2.md), which uses the rebuilt models and
> keeps v10.

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing
is promoted or installed. Intervals are nominal weekly-block bootstraps, not corrected for
the Plus search or repeated reuse of these seasons.

## What was compared

- **Frozen v10**, reproduced against its sealed stress forecasts.
- **Enhanced Pure:** v10 with only the six Core6 replica arms replaced by their Plus
  descendants. xRAPM, SDV, weights, side features and head are unchanged. On development,
  each family's variant is chosen each week from earlier matured games only; stress uses the
  development choice (darko: role_transition, ei: recency_90, epm: replica, openrapm: temporal_weight, pulse: responsive, xpm: feature_history).
- **Frontier:** the ensemble selected in #779.
- **Combined:** a weekly non-negative ridge blend of Enhanced Pure and Frontier on prior
  games. Final weights: 0.800 Pure, 0.236 Frontier.

This counts as two of the six BIL Pure changes allowed by the protocol.

## Common games

Development is 2,460 games (2021-22, 2022-23); stress is 3,680 (Gold 2023-25, Silver
2025-26). No fallbacks.

| Arm | Dev RMSE | Stress RMSE | Gold | Silver | Stress log loss | Slope | Stress minus v10 |
|---|---:|---:|---:|---:|---:|---:|---|
| Frozen v10 | 12.9532 | 13.7058 | 13.5950 | 13.9253 | 0.5808 | 1.042 |  |
| Enhanced Pure (Plus Core6 in v10) | 12.9529 | 13.7022 | 13.5921 | 13.9200 | 0.5808 | 1.043 | -0.004 [-0.008, +0.001] |
| Frontier ensemble (all10_ridge) | 13.0696 | 13.7514 | 13.6442 | 13.9638 | 0.5836 | 1.152 | +0.046 [+0.003, +0.087] |
| Learned blend of the two | 12.9867 | 13.7007 | 13.5950 | 13.9101 | 0.5816 | 1.136 | -0.005 [-0.018, +0.007] |

## Overlap and family value

Margin residual correlations (v10, Enhanced, Frontier): v10–Enhanced 0.9999,
v10–Frontier 0.9945, Enhanced–Frontier 0.9950. The three forecasts make
nearly the same errors, which leaves a blend little to gain.

RMSE change when a family is removed from Enhanced Pure (positive means it helped):

| Removed | Development | Stress |
|---|---|---|
| core6 | +0.002 [-0.014, +0.018] | +0.000 [-0.011, +0.011] |
| xrapm | +0.030 [-0.005, +0.063] | +0.045 [+0.020, +0.071] |
| sdv | +0.009 [-0.009, +0.026] | -0.001 [-0.014, +0.013] |

Only the xRAPM family shows stress value with an interval excluding zero. Removing Core6
changes almost nothing while xRAPM is present: the families overlap heavily.

## Controls

All three of v10, Enhanced Pure and the blend pass the #723 gain, interval, log-loss and
bias hurdles against Ten, Ten+Return and Ten Matched on both Gold and Silver.

## Decision (no prices used)

Under the development-only rule (lower development RMSE, log loss no worse by more than
0.001) the recorded decision is **`advance_enhanced`**. The margin is
-0.000 [-0.008, +0.007] RMSE: **a tie in practice**.
It is mechanical advancement as a research challenger, not evidence that the Plus ratings
improve v10. The blend is worse than v10 on development and does not advance. Frontier is
worse than v10 in both periods. v10 remains the frozen model; nothing is promoted.

## Closing-spread diagnostic (after the decision was written)

Evaluation only, from the pinned #671 lines. The close has information that a T−30
forecast may not, so this is not a like-clock comparison.

| Scope | Games | Close RMSE | v10 − close | Enhanced − close | Frontier − close | Blend − close |
|---|---:|---:|---|---|---|---|
| gold | 2455 | 13.541 | +0.054 [-0.044, +0.154] | +0.052 [-0.047, +0.151] | +0.104 [+0.003, +0.208] | +0.054 [-0.042, +0.154] |
| silver | 1225 | 13.922 | +0.004 [-0.124, +0.129] | -0.002 [-0.130, +0.124] | +0.042 [-0.103, +0.181] | -0.012 [-0.140, +0.113] |
| combined | 3680 | 13.669 | +0.037 [-0.040, +0.116] | +0.034 [-0.044, +0.112] | +0.083 [+0.001, +0.167] | +0.032 [-0.044, +0.111] |

No arm is shown to beat the close.

## Reproduce

Private output only. Predictions SHA-256 `9ad728f79795b64088e106424ad16dc2ab7f951aa002acc4d1a2cbf017209fca`.

```sh
python -m bil.evaluation.m12_pure_compare run --cache <shared.pkl> --suite <suite.pkl> \
  --data <data> --fixture <reference> --plus <plus> --ensemble <779> \
  --sealed <766/stress/predictions.json> --output <new-dir>
python -m bil.evaluation.m12_pure_compare close --cache <shared.pkl> --run <new-dir> \
  --lines <#671 lines.parquet>
```
