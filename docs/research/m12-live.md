# Partial-game and live forecasts (#796)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental** prototype. Nothing is promoted,
installed or enrolled.

**Result:** knowing the pregame forecast makes live forecasts much better all game, and who has the ball adds a little
late. **Starting line-ups, coach rotation habits and separate clutch settings did not pass.**

Rules were committed before scoring: [protocol](m12-live-protocol.md). Code: `src/bil/evaluation/m12_live_states.py`,
`m12_live.py` and `m12_clutch.py`. No market line is used.

**Data:** 6,061 of 6,140 regular-season games from 2021-22 to 2025-26, with 1,213,240 possession starts. The other
79 have no reviewed event stream. Every kept game's quarter scores add up to its final margin. Forecasts start after 400
games. Development chose; the tables show the later seasons (2023-24 to 2025-26).

## First quarter and first half

RMSE for the scaled pregame forecast, and the change from adding line-ups:

| Target | Spread of results (SD) | `scaled`, selected | `starters`, development | `starters`, later | `script`, later | Actual starters, later |
| --- | ---: | ---: | --- | --- | --- | --- |
| First half margin | 11.96 | 11.042 | +0.008 [−0.006, +0.024] | −0.001 [−0.006, +0.005] | +0.000 [−0.006, +0.009] | −0.006 [−0.017, +0.005] |
| First half total | 12.75 | 12.073 | +0.006 [−0.003, +0.017] | +0.002 [−0.004, +0.008] | +0.004 [−0.003, +0.011] | −0.003 [−0.016, +0.011] |
| First quarter margin | 8.66 | 8.303 | +0.004 [−0.005, +0.014] | +0.001 [−0.003, +0.004] | +0.003 [−0.002, +0.007] | −0.002 [−0.011, +0.006] |
| First quarter total | 8.51 | 8.223 | +0.003 [−0.017, +0.021] | +0.002 [−0.005, +0.009] | +0.001 [−0.010, +0.013] | −0.005 [−0.013, +0.004] |

Nothing helps, not even knowing the real starters. v10's full-game margin already includes these players, and one
quarter is mostly noise.

## Live forecasts

Once a minute, 174,838 states:

| Arm | Log loss | Brier | Margin RMSE | Total RMSE | Log loss against the row above | Clutch log loss |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| `clock_score` | 0.4896 | 0.1667 | 11.53 | 14.48 | — | 0.5021 |
| `pregame` | 0.4392 | 0.1460 | 10.42 | 13.63 | −0.0503 [−0.0582, −0.0424] | 0.4948 |
| `possession`, selected | 0.4388 | 0.1458 | 10.41 | 13.62 | −0.0005 [−0.0006, −0.0003] | 0.4879 |
| `lineup` | 0.4383 | 0.1457 | 10.41 | 13.62 | −0.0005 [−0.0007, −0.0002] | 0.4867 |
| `clutch` | 0.4383 | 0.1456 | 10.41 | 13.62 | −0.0000 [−0.0001, +0.0001] | 0.4867 |

- `lineup` was not selected: on development its gain was −0.0004 [−0.0008, +0.0001]. It did hold on later seasons, but
  it is tiny.
- `clutch` was therefore not eligible. Shown for information, it does not improve clutch log loss. It does widen the
  clutch margin range, which is too narrow otherwise: 80% ranges hold 75% without it and 82% with it.

By part of the game:

| Part | States | `clock_score` log loss | Selected | Change |
| --- | ---: | ---: | ---: | --- |
| First quarter | 44,511 | 0.6598 | 0.5658 | −0.0940 [−0.1079, −0.0802] |
| Second quarter | 43,617 | 0.5701 | 0.5059 | −0.0642 [−0.0747, −0.0536] |
| Third quarter | 43,626 | 0.4493 | 0.4164 | −0.0329 [−0.0388, −0.0267] |
| Fourth quarter | 43,084 | 0.2729 | 0.2621 | −0.0108 [−0.0132, −0.0081] |
| Last two minutes | 7,676 | 0.1550 | 0.1511 | −0.0039 [−0.0056, −0.0022] |
| Clutch, every possession | 21,288 | 0.5021 | 0.4879 | −0.0143 [−0.0181, −0.0102] |
| Overtime, every possession | 3,821 | 0.4745 | 0.4629 | −0.0116 [−0.0194, −0.0038] |

Is the win chance honest? All minutes, later seasons:

| Average forecast | Home team won | States |
| ---: | ---: | ---: |
| 3.0% | 2.9% | 20,761 |
| 15.1% | 14.1% | 12,180 |
| 25.1% | 23.8% | 13,161 |
| 35.1% | 35.4% | 14,010 |
| 45.1% | 44.7% | 15,278 |
| 55.0% | 54.0% | 16,295 |
| 65.0% | 66.0% | 17,001 |
| 75.0% | 75.5% | 17,469 |
| 85.0% | 84.8% | 17,388 |
| 96.9% | 97.1% | 31,295 |

80% ranges for the final margin hold 79.3%, and for the final total 82.0%. Fourth-quarter total ranges are too
wide (87%).

## Clutch play

Last five minutes of the fourth quarter within five points, against the rest of the fourth quarter. All five seasons:

| | Clutch | Rest | Difference |
| --- | ---: | ---: | --- |
| Seconds per possession | 14.2 | 15.0 | −0.752 [−0.847, −0.658] |
| Points per possession | 1.127 | 1.131 | −0.004 [−0.016, +0.009] |
| Free throws per possession | 0.395 | 0.243 | +0.152 [+0.143, +0.161] |
| Turnovers per possession | 0.124 | 0.147 | −0.022 [−0.026, −0.019] |
| Share of shots by the leading shooter on court | 0.312 | 0.261 | +0.051 [+0.046, +0.057] |

Late fouling explains part of the extra free throws and shorter possessions. "Leading shooter" is the player on court
with the most shots so far. Intervals resample games.

## Leads shrink, but less than #795 assumed

Share of an unexpected lead given back in the next quarter, 2021-22 and 2022-23:

| Quarter | Given back | Standard error |
| --- | ---: | ---: |
| Second | 11% | 2% |
| Third | 14% | 2% |
| Fourth | 16% | 1% |

The simulator fitted 21%. The effect is real, but the simulator also uses it to cover other sources of excess noise.

## Limits

- Every season had been seen in earlier work.
- States come from play-by-play corrected after the game. Whether a live feed could supply them in time is untested.
- Offensive fouls are found by a turnover at the same moment, because the event table has no foul type.
- No T−30 confirmed line-ups exist for these seasons, so expected starters come from recent games.
- Timeouts, injuries during the game and the shot clock are not used.

## Reproduce

```sh
python -m bil.evaluation.m12_live_states --cache <shared.pkl> --suite <suite.pkl> --data <data> --panel <panel-cache-v2> \
  --totals <#791 output> --output <states.npz>
python -m bil.evaluation.m12_live --states <states.npz> --output <dir>
python -m bil.evaluation.m12_clutch --data <data> --panel <panel-cache-v2> --output <clutch.json>
```

States SHA-256 `61f1957113ffb68f8fdfb833ff2a56ec9ce52aad2a53aeb51d20e758dcbcffc1`; selected live forecasts `58da281e79eff7f0eb01e0682cc2a8175b64129939ae7542d1b7ae61bf86fd3e`.
