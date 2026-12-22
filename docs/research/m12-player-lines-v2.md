# Calibrated player stat lines (#792)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing is promoted, installed or
enrolled.

**Result:** a new research head for eight stats, with honest ranges. Filtered skill rates give most of the gain. **Usage
from teammates listed out now helps**, unlike in #558, #559 and #609, but the effect is small and does not hold for
rebounds on later seasons.

Rules were committed before scoring: [protocol](m12-player-lines-v2-protocol.md). Code:
`src/bil/evaluation/m12_lines_rows.py` and `m12_lines.py`. No market line is used.

**Update (#837):** [learned minutes](m12-line-minutes.md) improve all eight stats and are now the offline choice. The tables below are
the original #792 results.

## Expected counts

Players who played: 51,123 player-games on development (2021-22, 2022-23) and 77,940 on stress (2023-24 to 2025-26).
Development chose; stress is reported. The baseline is #557's last-10-game rate on the same `Return-EB-v6` minutes.

| Stat | Selected mean | `recent` RMSE, dev | Selected, dev | `recent`, stress | Selected, stress | Stress change |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| Points | `redistribution` | 6.142 | 6.002 | 6.096 | 5.950 | −0.145 [−0.157, −0.133] |
| Rebounds | `redistribution` | 2.597 | 2.530 | 2.559 | 2.500 | −0.059 [−0.064, −0.054] |
| Assists | `redistribution` | 1.800 | 1.758 | 1.862 | 1.817 | −0.046 [−0.050, −0.042] |
| Threes | `environment` | 1.246 | 1.211 | 1.264 | 1.225 | −0.039 [−0.042, −0.037] |
| Steals | `environment` | 0.921 | 0.888 | 0.946 | 0.914 | −0.033 [−0.035, −0.031] |
| Blocks | `environment` | 0.732 | 0.710 | 0.756 | 0.731 | −0.024 [−0.026, −0.022] |
| Turnovers | `redistribution` | 1.193 | 1.156 | 1.193 | 1.154 | −0.038 [−0.041, −0.036] |
| Personal fouls | `redistribution` | 1.394 | 1.349 | 1.367 | 1.319 | −0.048 [−0.051, −0.045] |

What each step adds on stress, in RMSE:

| Stat | Skill rates (`kalman` − `recent`) | Game environment (`environment` − `kalman`) |
| --- | --- | --- |
| Points | −0.137 [−0.148, −0.125] | −0.0080 [−0.0104, −0.0056] |
| Rebounds | −0.057 [−0.062, −0.052] | −0.0029 [−0.0040, −0.0019] |
| Assists | −0.041 [−0.045, −0.037] | −0.0023 [−0.0031, −0.0016] |
| Threes | −0.039 [−0.041, −0.036] | −0.0006 [−0.0009, −0.0002] |
| Steals | −0.032 [−0.034, −0.030] | −0.0009 [−0.0013, −0.0005] |
| Blocks | −0.022 [−0.024, −0.020] | −0.0019 [−0.0025, −0.0013] |
| Turnovers | −0.036 [−0.038, −0.033] | −0.0022 [−0.0030, −0.0013] |
| Personal fouls | −0.045 [−0.048, −0.042] | −0.0014 [−0.0022, −0.0007] |

- Skill rates come from the DARKO+ v2 filter (#812), whose settings were fitted on 2008-09 to 2017-18. The filter #557
  used was trained through 2023, so its development scores did not count. These do.
- Expected pace, team totals and blowout chance (#791) add a small gain on every stat.
- With every projected player counted, and zero for those who sat, the selected means also beat the baseline on all
  eight stats.

## When teammates are out

RMSE change from `environment` to `redistribution`, on slates missing at least 20 usual minutes to players listed out at
T−30: 26,849 player-games on development and 42,268 on stress. Bias is forecast minus actual.

| Stat | Development | Stress | Stress bias without | Stress bias with | Used |
| --- | --- | --- | ---: | ---: | --- |
| Points | −0.0233 [−0.0350, −0.0124] | −0.0102 [−0.0187, −0.0018] | −0.220 | +0.062 | yes |
| Rebounds | −0.0046 [−0.0081, −0.0010] | −0.0010 [−0.0032, +0.0013] | −0.045 | +0.021 | yes |
| Assists | −0.0111 [−0.0146, −0.0077] | −0.0070 [−0.0099, −0.0044] | −0.051 | +0.027 | yes |
| Threes | −0.0006 [−0.0015, +0.0003] | +0.0001 [−0.0006, +0.0007] | −0.019 | +0.001 | no |
| Steals | −0.0001 [−0.0003, +0.0002] | −0.0001 [−0.0005, +0.0003] | −0.018 | −0.014 | no |
| Blocks | −0.0003 [−0.0008, +0.0002] | −0.0005 [−0.0010, −0.0000] | −0.013 | −0.003 | no |
| Turnovers | −0.0038 [−0.0061, −0.0018] | −0.0017 [−0.0029, −0.0005] | −0.016 | +0.013 | yes |
| Personal fouls | −0.0041 [−0.0058, −0.0026] | −0.0033 [−0.0044, −0.0023] | +0.005 | −0.002 | yes |

- **Likely reason the earlier versions failed (Inferred, not tested):** they guessed who was absent, set those players to zero and assumed the size of the
  boost. Here only a T−30 "out" listing counts, and the boost is learned from past games.
- The main benefit is level. Without it, teammates' points are 0.22 too low on these slates.
- **Rebounds passed on development but the gain is not clear on stress.** Points hold on stress overall, but not on
  2025-26 alone.
- **Turnovers are a fragile choice.** `environment` beat `kalman` on development by only 0.0001, and the rule requires
  that step first.

## Ranges and chances

Three shapes were compared on development. The recalibrated negative binomial won for every stat. Stress results:

| Stat | CRPS, Poisson | CRPS, selected | Log score, Poisson | Log score, selected | 50% range holds (should be) | 80% range holds (should be) |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Points | 3.415 | 3.207 | -3.733 | -3.062 | 57.2% (57.8%) | 85.2% (85.8%) |
| Rebounds | 1.332 | 1.316 | -2.246 | -2.179 | 65.0% (65.1%) | 88.2% (88.2%) |
| Assists | 0.916 | 0.911 | -1.788 | -1.762 | 71.5% (71.7%) | 90.9% (91.0%) |
| Threes | 0.580 | 0.578 | -1.308 | -1.297 | 79.0% (79.1%) | 93.5% (93.5%) |
| Steals | 0.441 | 0.440 | -1.124 | -1.120 | 84.4% (84.3%) | 94.6% (94.5%) |
| Blocks | 0.303 | 0.302 | -0.822 | -0.818 | 86.3% (86.3%) | 95.1% (95.2%) |
| Turnovers | 0.576 | 0.575 | -1.357 | -1.354 | 78.8% (78.8%) | 93.4% (93.5%) |
| Personal fouls | 0.714 | 0.713 | -1.618 | -1.608 | 72.0% (72.5%) | 92.3% (92.5%) |

Counts are whole numbers, so a range cannot hold exactly 50% or 80%. "Should be" is the chance the forecast itself gives
that range. All are within one point of it.

Poisson is far too narrow for points and close for rare stats, where the gain is small.

**Chance to go over a half-point line** set at the baseline's own forecast, on stress:

| Stat | Went over | Average forecast | Brier, baseline | Brier, selected | Change |
| --- | ---: | ---: | ---: | ---: | --- |
| Points | 45.5% | 45.3% | 0.2507 | 0.2416 | −0.0091 [−0.0099, −0.0084] |
| Rebounds | 45.5% | 45.3% | 0.2494 | 0.2400 | −0.0094 [−0.0102, −0.0086] |
| Assists | 43.3% | 42.9% | 0.2442 | 0.2348 | −0.0094 [−0.0100, −0.0087] |
| Threes | 36.8% | 36.8% | 0.2140 | 0.2050 | −0.0090 [−0.0097, −0.0083] |
| Steals | 39.8% | 39.5% | 0.2334 | 0.2202 | −0.0132 [−0.0142, −0.0123] |
| Blocks | 28.6% | 28.5% | 0.1950 | 0.1846 | −0.0105 [−0.0112, −0.0098] |
| Turnovers | 42.3% | 42.1% | 0.2393 | 0.2273 | −0.0120 [−0.0128, −0.0112] |
| Personal fouls | 45.9% | 45.7% | 0.2460 | 0.2339 | −0.0121 [−0.0130, −0.0113] |

These lines are not market lines. Beating them says nothing about beating a sportsbook.

## Export for the simulator

`lines.csv` has one row per projected player in the 6,140 games: minutes, and for each stat the mean and the 10th, 25th,
50th, 75th and 90th percentiles, given that he plays. It holds no result. It is private and stays outside the repository.
SHA-256 `60961131f79e64766f88ceee12cc9b47cdefca761717ff64420b49a3177943d2`.

## Correction after review

An independent review found these problems in the first run. All were fixed and everything was rerun:

- Team totals on early development games came from an arm chosen on all of development. They now come from the arm that
  led on earlier games. The #791 forecasts are unchanged.
- One scaling constant was averaged over seasons later than some training rows. It is now a fixed round number.
- The log score cut off very small chances, the Poisson baseline was only nearly Poisson, and players at exactly 28
  minutes were in the wrong group.
- Players who appeared without projected minutes were not counted. There were 350–499 a season.

The only choice that changed is turnovers, from `kalman` to `redistribution`.

## Limits

- Every season here had been seen in earlier work, and intervals are not corrected for eight stats or repeated use.
- Stats are forecast one at a time. A player's points are not tied to his threes, and a team's players do not add up to
  its total. That is #795's job.
- Ranges assume the player plays. Players still listed as uncertain at T−30 get one learned adjustment.
- These errors are not comparable with #557's published ones, which used different minutes and a different player pool.

## Reproduce

```sh
python -m bil.evaluation.m12_totals ... --output <totals>      # see m12-totals-head.md
python -m bil.evaluation.m12_lines_rows --cache <shared.pkl> --data <data> --panel <panel-cache-v2> \
  --darko <#812 output> --totals <totals> --output <rows.npz>
python -m bil.evaluation.m12_lines --rows <rows.npz> --output <new-dir>
```
