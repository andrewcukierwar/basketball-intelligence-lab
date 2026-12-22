# Frontier 2.0 v2 ensemble (#814)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing is
promoted or installed.

**Result: `all10_stacking` is selected, at 13.7290 on stress.** It does not clearly beat the first
ensemble (13.7514), equal weights (13.7337) or its best member, xPM+ alone (13.7216). It does not
beat xRAPM v10 (13.7058).

Method: [protocol section 11.11](m12-frontier-protocol.md). Members: [m12-plus-v2.md](m12-plus-v2.md).

## Scores

Only the all-ten blends could be selected, by development RMSE. Core6 is a comparison.

| Blend | Development | Stress | Stress log loss | Calibration slope |
| --- | ---: | ---: | ---: | ---: |
| All ten, equal | 13.0152 | 13.7337 | 0.5812 | 1.062 |
| All ten, family balanced | 13.0697 | 13.7467 | 0.5815 | 1.061 |
| All ten, constrained | 13.0257 | 13.7577 | 0.5822 | 1.062 |
| All ten, ridge | 13.0478 | 13.7347 | 0.5814 | 1.059 |
| **All ten, stacking** | 13.0110 | 13.7290 | 0.5811 | 1.072 |
| All ten, context | 13.0491 | 13.7348 | 0.5815 | 1.059 |
| Core6, equal | 13.0000 | 13.7467 | 0.5819 | 1.065 |
| Core6, constrained | 13.0111 | 13.7589 | 0.5824 | 1.062 |
| Core6, ridge | 13.0215 | 13.7426 | 0.5818 | 1.058 |
| Core6, stacking | 13.0011 | 13.7406 | 0.5816 | 1.074 |
| Core6, context | 13.0220 | 13.7421 | 0.5817 | 1.057 |
| First ensemble | 13.0696 | 13.7514 | 0.5836 | 1.152 |
| Ten, common head | 13.0574 | 13.7756 | 0.5839 | 1.063 |
| xRAPM v10 | 12.9532 | 13.7058 | 0.5808 | 1.042 |

The family-balanced Core6 blend is left out because Core6 has one group, which makes it the equal blend.
The original Ten, with its own head, scored 14.0959 on stress.

The selected blend's difference in RMSE from each reference:

| Against | Development | Stress |
| --- | --- | --- |
| Equal weights, all ten | −0.004 [−0.011, +0.002] | −0.005 [−0.015, +0.005] |
| First ensemble | −0.059 [−0.106, −0.010] | −0.022 [−0.065, +0.019] |
| Ten, common head | −0.046 [−0.098, +0.006] | −0.047 [−0.102, +0.007] |
| xRAPM v10 | +0.058 [+0.015, +0.104] | +0.023 [−0.009, +0.055] |
| Core6, equal weights | not computed | −0.018 [−0.029, −0.008] |
| Core6, stacking | not computed | −0.012 [−0.020, −0.004] |
| xPM+ alone | not computed | +0.007 [−0.032, +0.048] |

## What it shows

- **The members agree too much for weights to matter.** Their errors correlate 0.984 to 0.997. The
  selected blend and equal weights are a tie.
- **Forecasts are better scaled.** The calibration slope is 1.072, against 1.152 for the first ensemble; 1
  is ideal. Blending ratings before the game head was meant to do this, but the members changed too, so
  the cause is not isolated.
- **The four extra families help a little on stress.** All ten beat Core6 by 0.012 to 0.018, but Core6
  was better on development (13.0000 against 13.0110).
- **Unconstrained weights did not help.** `ridge` gives at least one family a negative weight in
  84% of weeks. `context` moved an early-season weight by as much as 0.45 and still did no better.
- **Player ratings:** the selected blend is slightly worse than equal weights on player possessions,
  +0.0013 [+0.0003, +0.0024].

## Weights and family value

The last two columns are the RMSE change when a family is removed. Positive means it helped.

| Family | Final weight | Weekly spread | Development | Stress |
| --- | ---: | ---: | ---: | ---: |
| xpm | 0.31 | 0.057 | +0.0030 | +0.0088 |
| openrapm | 0.16 | 0.044 | +0.0084 | −0.0019 |
| lebron | 0.13 | 0.026 | +0.0011 | +0.0052 |
| pulse | 0.11 | 0.013 | +0.0025 | −0.0004 |
| pipm | 0.06 | 0.012 | −0.0025 | +0.0026 |
| epm | 0.06 | 0.023 | +0.0008 | −0.0031 |
| ei | 0.05 | 0.016 | +0.0013 | −0.0023 |
| darko | 0.05 | 0.010 | −0.0018 | −0.0007 |
| arc | 0.04 | 0.020 | −0.0024 | −0.0022 |
| bpm | 0.04 | 0.014 | −0.0033 | +0.0008 |

xPM+ carries almost a third of the weight. Only removing xPM+ or LEBRON+ costs more than 0.003 on
stress. These changes have no intervals and most are too small to interpret.

## Limits

- **Members were chosen on all of development,** so every blend's development score is slightly
  favourable. Averaging the members' margins scores 13.0195 that way and 13.0461 when each week's
  members are chosen from earlier games only.
- **All seasons here have been seen before.** v1 and v10 stress scores were known before this design.
- **Rerun after review:** the first scored run selected the same blend, with 13.0118 on development and
  13.7314 on stress. An independent review then found errors in LEBRON, PIPM and two blend modes
  (protocol section 11.13). They were fixed and everything affected was rerun. Two bugs stopped earlier attempts before any
  score was read: an exact tie between two identical OpenRAPM variants, and a misnamed reference.

## Locked for #781

Members and arms: arc `no_shot_luck`, bpm `memory`, darko `full`, ei `data_refresh`, epm `skills_tierf_od`, lebron `full`, openrapm `window`, pipm `recency`, pulse `data_refresh`, xpm `targets`.

Predictions SHA-256 `b341a3cba78628c69b57503a92cfa5bc22aae9b0b478a99fd9cb5d6fe136eb78`. Scored commit `eb1b6674`. The run also saves
the selected signal, weekly weights and blended ratings, all private.
