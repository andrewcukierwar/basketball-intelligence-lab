# v10 with the rebuilt Frontier 2.0 models (#781, second run)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
**Decision: keep v10.** Putting the rebuilt Core6 ratings into v10, or blending v10 with the new
Frontier ensemble, did not improve development. Nothing is promoted.

This replaces the decision in the [first run](m12-pure-combined.md), which used the superseded Plus
models (ADR-0091). The method, blend and decision rule are unchanged.

## What was compared

- **v10:** frozen. It reproduces its sealed stress forecasts.
- **Enhanced:** v10 with only its six Core6 ratings replaced by the rebuilt ones (#810–#812,
  #815–#817). On development, each week uses the variant that led on earlier games. Stress uses the
  development choice.
- **Frontier:** the rebuilt ten-model ensemble (#814). On development, each week uses the blend that led on earlier
  games: the equal blend for the first 252 games, then stacking. Stress uses stacking, the development choice.
- **Combined:** a weekly ridge blend of Enhanced and Frontier, fitted on earlier games. Final
  weights are 0.675 and 0.367.

## Scores

Margin RMSE, lower is better. Development is 2,460 games in 2021-22 and 2022-23. Stress is 3,680 games in
2023-24 to 2025-26, and never decides. No game used a fallback.

| Arm | Development | Stress | Stress log loss | Slope | Development minus v10 | Stress minus v10 |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| v10 | **12.9532** | 13.7058 | 0.5808 | 1.042 | | |
| Enhanced | 12.9577 | 13.7014 | 0.5806 | 1.045 | +0.005 [−0.005, +0.014] | −0.004 [−0.013, +0.004] |
| Frontier | 13.0114 | 13.7290 | 0.5811 | 1.072 | +0.058 [+0.015, +0.104] | +0.023 [−0.009, +0.055] |
| Combined | 12.9753 | 13.6980 | 0.5815 | 1.143 | +0.022 [+0.002, +0.043] | −0.008 [−0.022, +0.006] |

**Combined has the lowest stress error, but it is clearly worse than v10 on development.** Its stress gain
is not clear, and choosing it for that would be choosing on stress.

v10, Enhanced and Combined all still pass the #723 gain, interval, log-loss and bias hurdles against Ten,
Ten + Return and Ten Matched on both Gold and Silver.

## Overlap and family value

Errors correlate 0.9998 between v10 and Enhanced and 0.9969 between v10 and Frontier.

RMSE change when a family is removed from Enhanced. Positive means it helped.

| Removed | Development | Stress |
| --- | --- | --- |
| Core6 | −0.003 [−0.015, +0.009] | +0.001 [−0.006, +0.009] |
| xRAPM | +0.027 [−0.007, +0.061] | +0.038 [+0.013, +0.063] |
| SDV | +0.010 [−0.007, +0.027] | −0.002 [−0.015, +0.010] |

- Only the xRAPM rating adds clear value on stress. Enhanced without it scores 13.7393. That arm still has SDV and
  the side inputs built from xRAPM ratings, so it is not a Core6-only or xRAPM-free forecast.
- Removing Core6 changes almost nothing. The rebuilt models are better on their own, but the rest of
  Enhanced (xRAPM, SDV and the game-level inputs) already covers what they add here.

## All eight BIL Pure changes

The first limit was six. The maintainer approved two more for this rerun.

| Change | Development | Stress | Beat v10 on development |
| --- | ---: | ---: | --- |
| v10 | 12.9532 | 13.7058 | |
| #781 first run: Enhanced | 12.9529 | 13.7022 | by 0.0003, a tie; superseded |
| #781 first run: Combined | 12.9867 | 13.7007 | no |
| #782: availability | 12.9556 | 13.7063 | no |
| #782: lineup | 12.9659 | 13.7040 | no |
| #782: roles | 12.9615 | 13.7071 | no |
| #782: interactions | 12.9728 | 13.7051 | no |
| #781 second run: Enhanced | 12.9577 | 13.7014 | no |
| #781 second run: Combined | 12.9753 | 13.6980 | no |

The first run's Enhanced arm passed the rule by 0.0003. It is not carried forward: it was a tie, and its
ratings came from the models this rebuild replaces.

## Against the closing line

Computed after the decision was written, from the pinned #671 lines. The close can use news after T−30, so
this is not a like-for-like comparison.

| Scope | Games | Close RMSE | v10 | Enhanced | Frontier | Combined |
| --- | ---: | ---: | --- | --- | --- | --- |
| Stress | 3,680 | 13.669 | +0.037 [−0.040, +0.116] | +0.033 [−0.046, +0.111] | +0.060 [−0.016, +0.137] | +0.029 [−0.047, +0.106] |
| Gold | 2,455 | 13.541 | +0.054 [−0.044, +0.154] | +0.051 [−0.049, +0.149] | +0.070 [−0.021, +0.160] | +0.050 [−0.045, +0.144] |
| Silver | 1,225 | 13.922 | +0.004 [−0.124, +0.129] | −0.002 [−0.134, +0.129] | +0.041 [−0.103, +0.186] | −0.011 [−0.144, +0.120] |

No arm is shown to beat the close.

## Limits

- Every season here had been seen before, and intervals are not corrected for repeated use.
- An independent review found that the first version of this run gave Frontier and Combined a blend chosen on all of
  development. It is now chosen week by week. Development moved by 0.0004 and 0.0001, stress did not move, and the
  decision is the same.
- The list of candidate blends and variants was still written by people who had seen these seasons.

## Reproduce

Run as in the [first report](m12-pure-combined.md#reproduce), with `--plus` and `--ensemble` pointing at the v2
outputs. Predictions SHA-256 `aa9dee5173f7da70eb6f96d51786d5b0cf724df9aa723f287161fb43b2773003`.
