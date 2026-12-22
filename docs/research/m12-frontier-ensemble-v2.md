# Frontier 2.0 v2 ensemble (#814)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing is
promoted or installed.

**Result: `all10_stacking` is selected, at 13.7314 on stress.** It does not clearly beat the first
ensemble (13.7514), equal weights (13.7359) or its best member, xPM+ alone (13.7216). It does not
beat xRAPM v10 (13.7058).

Method: [protocol section 11.11](m12-frontier-protocol.md). Members: [m12-plus-v2.md](m12-plus-v2.md).

## Scores

Only the all-ten blends could be selected, by development RMSE. Core6 is a comparison.

| Blend | Development | Stress | Stress log loss | Calibration slope |
| --- | ---: | ---: | ---: | ---: |
| All ten, equal | 13.0161 | 13.7359 | 0.5813 | 1.062 |
| All ten, family balanced | 13.0704 | 13.7479 | 0.5815 | 1.060 |
| All ten, constrained | 13.0273 | 13.7600 | 0.5823 | 1.063 |
| All ten, ridge | 13.0410 | 13.7353 | 0.5815 | 1.060 |
| **All ten, stacking** | 13.0118 | 13.7314 | 0.5812 | 1.073 |
| All ten, context | 13.0424 | 13.7352 | 0.5815 | 1.060 |
| Core6, equal | 13.0000 | 13.7467 | 0.5819 | 1.065 |
| Core6, constrained | 13.0111 | 13.7589 | 0.5824 | 1.062 |
| Core6, ridge | 13.0215 | 13.7426 | 0.5818 | 1.058 |
| Core6, stacking | 13.0011 | 13.7406 | 0.5816 | 1.074 |
| Core6, context | 13.0222 | 13.7424 | 0.5818 | 1.057 |
| First ensemble | 13.0696 | 13.7514 | 0.5836 | 1.152 |
| Ten, common head | 13.0574 | 13.7756 | 0.5839 | 1.063 |
| xRAPM v10 | 12.9532 | 13.7058 | 0.5808 | 1.042 |

The family-balanced Core6 blend is left out because Core6 has one group, which makes it the equal blend.
The original Ten, with its own head, scored 14.0959 on stress.

The selected blend's difference in RMSE from each reference:

| Against | Development | Stress |
| --- | --- | --- |
| Equal weights, all ten | −0.004 [−0.011, +0.002] | −0.005 [−0.014, +0.006] |
| First ensemble | −0.058 [−0.105, −0.009] | −0.020 [−0.062, +0.021] |
| Ten, common head | −0.046 [−0.097, +0.006] | −0.044 [−0.100, +0.009] |
| xRAPM v10 | +0.059 [+0.016, +0.104] | +0.026 [−0.007, +0.058] |
| Core6, equal weights | not computed | −0.015 [−0.025, −0.006] |
| Core6, stacking | not computed | −0.009 [−0.016, −0.002] |
| xPM+ alone | not computed | +0.010 [−0.030, +0.050] |

## What it shows

- **The members agree too much for weights to matter.** Their errors correlate 0.984 to 0.997. The
  selected blend and equal weights are a tie.
- **Blending ratings before the game head fixed the scale.** The calibration slope is 1.073, against
  1.152 for the first ensemble. A slope of 1 is ideal.
- **The four extra families help a little on stress.** All ten beat Core6 by 0.009 to 0.015, but Core6
  was better on development (13.0000 against 13.0118).
- **Unconstrained weights are unstable.** `ridge` gives at least one family a negative weight in 86%
  of weeks. Early-season weights changed almost nothing: every shift is below 0.003.
- **Player ratings:** the selected blend is slightly worse than equal weights on player possessions,
  +0.0012 [+0.0002, +0.0023].

## Weights and family value

The last two columns are the RMSE change when a family is removed. Positive means it helped.

| Family | Final weight | Weekly spread | Development | Stress |
| --- | ---: | ---: | ---: | ---: |
| xpm | 0.33 | 0.064 | +0.0033 | +0.0112 |
| openrapm | 0.16 | 0.044 | +0.0087 | −0.0018 |
| pulse | 0.11 | 0.013 | +0.0025 | −0.0001 |
| lebron | 0.10 | 0.015 | +0.0004 | +0.0027 |
| pipm | 0.06 | 0.012 | −0.0024 | +0.0030 |
| epm | 0.06 | 0.023 | +0.0009 | −0.0030 |
| darko | 0.05 | 0.010 | −0.0018 | −0.0006 |
| ei | 0.05 | 0.016 | +0.0013 | −0.0023 |
| arc | 0.04 | 0.020 | −0.0023 | −0.0021 |
| bpm | 0.04 | 0.014 | −0.0034 | +0.0007 |

xPM+ carries a third of the weight and is the only family whose removal costs more than 0.003 on
stress. These changes have no intervals and most are too small to interpret.

## Limits

- **Members were chosen on all of development,** so every blend's development score is slightly
  favourable. Averaging the members' margins scores 13.0201 that way and 13.0466 when each week's
  members are chosen from earlier games only.
- **All seasons here have been seen before.** v1 and v10 stress scores were known before this design.
- The blend was not changed after its scores were seen. Two bugs stopped earlier attempts before any
  score was read: an exact tie between two identical OpenRAPM variants, and a misnamed reference.

## Locked for #781

Members and arms: arc `no_shot_luck`, bpm `memory`, darko `full`, ei `data_refresh`, epm `skills_tierf_od`, lebron `full`, openrapm `window`, pipm `recency`, pulse `data_refresh`, xpm `targets`.

Predictions SHA-256 `37341427559f576fbad13831f144926cf807d13cf290aa488188c3982d73eeb5`. Scored commit `eb3da8f2`. The run also saves
the selected signal, weekly weights and blended ratings, all private.
