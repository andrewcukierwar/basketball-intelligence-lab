# Partial-game and live forecasts (#796)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental** prototype. Nothing is promoted,
installed or enrolled.

**Result:** knowing the pregame forecast makes live forecasts much better all game, and who has the ball adds a little
late. **Starting line-ups, coach rotation habits and separate clutch settings did not pass.**

Rules were committed before scoring: [protocol](m12-live-protocol.md). Code: `src/bil/evaluation/m12_live_states.py`,
`m12_live.py` and `m12_clutch.py`. No market line is used.

**Data:** 6,061 of 6,140 regular-season games from 2021-22 to 2025-26, with 1,200,130 possession starts. The other
79 have no reviewed event stream. Every kept game's quarter scores add up to its final margin. Forecasts start after 400
games. Development chose; the tables show the later seasons (2023-24 to 2025-26).

## First quarter and first half

RMSE for the scaled pregame forecast, and the change from adding line-ups:

| Target | Spread of results (SD) | `scaled`, selected | `starters`, development | `starters`, later | `script`, later | Actual starters, later |
| --- | ---: | ---: | --- | --- | --- | --- |
| First half margin | 11.96 | 11.042 | +0.008 [−0.006, +0.024] | −0.001 [−0.006, +0.005] | +0.001 [−0.006, +0.009] | −0.006 [−0.017, +0.005] |
| First half total | 12.75 | 12.073 | +0.006 [−0.003, +0.017] | +0.002 [−0.004, +0.008] | +0.004 [−0.003, +0.012] | −0.003 [−0.016, +0.011] |
| First quarter margin | 8.66 | 8.303 | +0.004 [−0.005, +0.014] | +0.001 [−0.003, +0.004] | +0.002 [−0.002, +0.007] | −0.002 [−0.011, +0.006] |
| First quarter total | 8.51 | 8.223 | +0.003 [−0.017, +0.021] | +0.002 [−0.005, +0.009] | +0.001 [−0.010, +0.013] | −0.005 [−0.013, +0.004] |

Nothing helps, not even knowing the real starters. v10's full-game margin already includes these players, and one
quarter is mostly noise.

## Live forecasts

Once a minute, 174,439 states:

| Arm | Log loss | Brier | Margin RMSE | Total RMSE | Log loss against the arm before it | Clutch log loss |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| `clock_score` | 0.4904 | 0.1670 | 11.55 | 14.50 | — | 0.5145 |
| `pregame` | 0.4400 | 0.1462 | 10.44 | 13.64 | −0.0504 [−0.0583, −0.0425] | 0.5071 |
| `possession`, selected | 0.4395 | 0.1461 | 10.43 | 13.63 | −0.0005 [−0.0007, −0.0003] | 0.4998 |
| `lineup` | 0.4390 | 0.1459 | 10.42 | 13.63 | −0.0005 [−0.0007, −0.0002] | 0.4985 |
| `clutch` | 0.4395 | 0.1460 | 10.43 | 13.63 | −0.0000 [−0.0001, +0.0000] | 0.5001 |

- `lineup` was not selected: on development its gain was −0.0004 [−0.0008, +0.0001]. It did hold on later seasons, but
  it is tiny.
- `clutch` adds separate clutch coefficients and spread to `possession`. It failed: log loss in clutch states changed by
  +0.0019 [−0.0008, +0.0051] on development. It does fix the clutch margin range, which is too narrow otherwise:
  80% ranges hold 75% without it and 82% with it.

By part of the game:

| Part | States | `clock_score` log loss | Selected | Change |
| --- | ---: | ---: | ---: | --- |
| First quarter | 43,617 | 0.6607 | 0.5662 | −0.0945 [−0.1084, −0.0807] |
| Second quarter | 43,608 | 0.5721 | 0.5076 | −0.0645 [−0.0750, −0.0539] |
| Third quarter | 43,612 | 0.4519 | 0.4182 | −0.0338 [−0.0398, −0.0275] |
| Fourth quarter | 43,602 | 0.2768 | 0.2659 | −0.0109 [−0.0135, −0.0081] |
| Last two minutes | 7,278 | 0.1569 | 0.1526 | −0.0043 [−0.0061, −0.0024] |
| Clutch, every possession | 23,878 | 0.5145 | 0.4998 | −0.0147 [−0.0188, −0.0103] |
| Overtime, every possession | 3,712 | 0.4828 | 0.4708 | −0.0120 [−0.0200, −0.0039] |

Is the win chance honest? All minutes, later seasons:

| Average forecast | Home team won | States |
| ---: | ---: | ---: |
| 3.0% | 2.9% | 20,584 |
| 15.1% | 14.1% | 12,191 |
| 25.1% | 23.8% | 13,140 |
| 35.1% | 35.4% | 13,993 |
| 45.1% | 44.6% | 15,286 |
| 55.0% | 54.1% | 16,352 |
| 65.0% | 66.1% | 16,951 |
| 75.0% | 75.5% | 17,488 |
| 85.0% | 84.8% | 17,352 |
| 96.9% | 97.1% | 31,102 |

80% ranges for the final margin hold 79.3%, and for the final total 82.1%. Fourth-quarter total ranges are too
wide (87%).

## Clutch play

Last five minutes of the fourth quarter or overtime within five points, against the rest of the fourth quarter and
overtime. All five seasons:

| | Clutch | Rest | Difference |
| --- | ---: | ---: | --- |
| Seconds per possession | 14.8 | 15.0 | −0.219 [−0.314, −0.120] |
| Points per possession | 1.151 | 1.135 | +0.016 [+0.004, +0.028] |
| Free throws per possession | 0.394 | 0.244 | +0.149 [+0.140, +0.158] |
| Turnovers per possession | 0.127 | 0.147 | −0.020 [−0.024, −0.016] |
| Share of shots by the leading shooter on court | 0.311 | 0.261 | +0.049 [+0.044, +0.055] |

Late fouling explains part of the extra free throws. "Leading shooter" is the player on court
with the most shots so far.

## Leads shrink, but less than #795 assumed

Share of an unexpected lead given back in the next quarter, 2021-22 and 2022-23:

| Quarter | Given back | Standard error |
| --- | ---: | ---: |
| Second | 11% | 2% |
| Third | 14% | 2% |
| Fourth | 16% | 1% |

The simulator fitted 21%. The effect is real, but the simulator also uses it to cover other sources of excess noise.

## Correction after review

An independent review of the first run found these errors. All were fixed and everything was rerun. **No selection
changed.**

- A foul could be read as offensive because of a turnover in the next possession, which was still to come.
- The first state of each game already knew who would win the opening tip.
- About 13,000 leftover rows at period ends and unresolved possessions were scored as states.
- The bonus started one foul late.
- The coach script followed the team, so a new coach inherited the last one's habits.
- Clutch left out overtime, and its separate-settings test had been skipped.
- The clutch table used 10 extra games and fewer, unclustered resamples.

## Limits

- Every season had been seen in earlier work.
- States come from play-by-play corrected after the game. Whether a live feed could supply them in time is untested.
- Offensive fouls are found by a turnover at the same moment, because the event table has no foul type.
- Coaches are the assigned head coaches in the reviewed context release, compiled after the fact. 28 team-games have none.
- No T−30 confirmed line-ups exist for these seasons, so expected starters come from recent games.
- Timeouts, injuries during the game and the shot clock are not used.

## Reproduce

```sh
python -m bil.evaluation.m12_live_states --cache <shared.pkl> --suite <suite.pkl> --data <data> --panel <panel-cache-v2> \
  --totals <#791 output> --output <states.npz>
python -m bil.evaluation.m12_live --states <states.npz> --output <dir>
python -m bil.evaluation.m12_clutch --data <data> --panel <panel-cache-v2> --states <states.npz> --output <clutch.json>
```

States SHA-256 `903e68b8f35ea5d61e4ad0a783e2bc2e66e9af98e770854b3331ba8b935f0206`; selected live forecasts `a123c3c2e7999882a6d7dd518f5333c08c552529bf55845b818b03f76b47f4a7`.
