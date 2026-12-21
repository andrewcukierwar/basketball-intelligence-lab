# Ten arms on identical Return-EB-v6 minutes (#767)

`retrospective_exposed`, `prospective_claim: false`. Player ratings, frozen calibration heads
and frozen Ten weights are unchanged. Nothing was refit on the arms and no market input was
read. Full metrics: [m12-frontier-replay-v6.json](m12-frontier-replay-v6.json). Runner:
`bil.evaluation.m12_frontier_replay`.

## Recovery and shared inputs

The original Ten (14.0959), Ten + Return (13.8930) and matched Return-EB
(13.8952) scores are recovered from the sealed v10 predictions, and every arm's
original-minutes replay matches the #536 fixture per game. The rebuilt v6 minutes reproduce
v10's minute RMSE exactly (6.9721 combined; players were not compared row by row,
because v10 did not persist its minutes). Every signal and head reads one shared object of
games, teams, dates, travel, availability panel, minutes and context features
(digest `d2cc63565cad98cc…`), and the runner fails if a fit changes it.
Frozen-head probabilities come from each arm's own frozen head on both minute sets; the Ten
rows use one shared normal sigma on both.

## Waterfall (3,680 games, combined RMSE)

| Step | RMSE | Paired change [95% week interval] |
| --- | ---: | --- |
| Original Ten | 14.0959 | |
| Return-EB out-player minutes | 13.8930 | -0.203 [-0.291, -0.123] |
| Matched Return-EB | 13.8952 | +0.002 [-0.002, +0.008] |
| Exact `Return-EB-v6` minutes | 13.8526 | -0.043 [-0.076, -0.009] |
| Common context head and calibration | 13.7756 | -0.077 [-0.134, -0.019] |
| v10 (its own ratings and rating-derived features) | 13.7058 | -0.070 [-0.127, -0.015] |

**Data expansion** and **ensemble refits** are zero in this study by construction. They are
measured by the Plus studies (#769–#778) and the ensemble (#779).

About 0.32 of the 0.39 gap between the original Ten and v10 comes from minutes and context
that the Ten can use unchanged. On equal inputs v10 leads the Ten by 0.07.

## Arms

Frozen-head columns are stress only. The common head also covers development.

| Arm | Original minutes, frozen head | v6, frozen head | v6, common head | Gold | Silver | Log loss | Dev (2021-23) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| epm_v2 | 14.2374 | 14.0397 | 13.8582 | 13.7112 | 14.1480 | 0.5885 | 13.0728 |
| ei_daily | 14.3116 | 14.1292 | 13.9237 | 13.7714 | 14.2241 | 0.5908 | 13.1038 |
| darko_dpm | 14.2867 | 14.0693 | 13.8968 | 13.7444 | 14.1972 | 0.5891 | 13.0780 |
| lebron | 14.2641 | 14.0453 | 13.9432 | 13.7828 | 14.2591 | 0.5917 | 13.3253 |
| openrapm | 14.1521 | 13.9449 | 13.8904 | 13.7879 | 14.0935 | 0.5882 | 13.2348 |
| pipm_classic | 14.5727 | 14.4272 | 14.0129 | 13.8680 | 14.2989 | 0.5938 | 13.5583 |
| bpm_bpm2 | 14.1551 | 13.9285 | 13.8106 | 13.6820 | 14.0648 | 0.5844 | 13.2830 |
| xpm | 14.1654 | 13.9663 | 13.8120 | 13.7063 | 14.0216 | 0.5859 | 13.1000 |
| current_pulse | 14.2728 | 14.0642 | 13.8808 | 13.7389 | 14.1608 | 0.5874 | 13.0932 |
| arc | 14.2518 | 14.0879 | 13.8925 | 13.7349 | 14.2031 | 0.5890 | 13.1202 |
| **Ten** | 14.0959 | 13.8526 | 13.7756 | 13.6704 | 13.9842 | 0.5839 | 13.0574 |

Each arm against the Ten, both under the common head:

| Arm | RMSE difference [95% week interval] |
| --- | --- |
| epm_v2 | +0.083 [+0.038, +0.126] |
| ei_daily | +0.148 [+0.094, +0.202] |
| darko_dpm | +0.121 [+0.060, +0.183] |
| lebron | +0.168 [+0.097, +0.240] |
| openrapm | +0.115 [+0.061, +0.169] |
| pipm_classic | +0.237 [+0.154, +0.327] |
| bpm_bpm2 | +0.035 [-0.032, +0.101] |
| xpm | +0.036 [-0.011, +0.082] |
| current_pulse | +0.105 [+0.046, +0.165] |
| arc | +0.117 [+0.049, +0.184] |

## Misses

All 3,680 stress and 2,460 development games are scored by every arm. The share of projected
minutes without an arm rating is at most 0.08% (xpm).

## Limits

- The common head trains on pre-2021 games with the shared #684 slot sums for every arm, and
  rescales each arm onto that scale with earlier games only. The #684 rating is BIL's, so it
  anchors the scale but enters no 2021+ forecast.
- The head was designed during v3 work on these seasons. It favors no arm by construction,
  but it is not an untouched design.
- Intervals are nominal; eleven signals are compared.
