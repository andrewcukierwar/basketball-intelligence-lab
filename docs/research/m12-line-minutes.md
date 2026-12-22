# Learned minutes in the player stat lines (#837)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing live, sealed or enrolled changed.
[Protocol](m12-line-minutes-protocol.md), committed before any stat was scored.

**Answer: yes.** Minutes learned only from players who appeared improve all eight stats in every period. They replace v10's projection as the
offline choice for [stat lines](m12-player-lines-v2.md).

**Update (#845):** adding the [opponent, form and home court](m12-line-context.md) improves these lines by a further 0.2%.

## Results

Change against #792's lines, averaged over the eight stats, on players who appeared. CRPS scores the whole forecast range; lower is better.
Choosing seasons are 2018-19 to 2022-23 (121,433 player-games). Later seasons are 2023-24 to 2025-26 (77,940) and were only reported.

| Minutes | CRPS, choosing | CRPS, later | RMSE, choosing | RMSE, later | Passed |
| --- | --- | --- | --- | --- | --- |
| `trees` (#835) | −0.6% [−0.6, −0.5] | −0.7% [−0.8, −0.6] | −0.3% [−0.4, −0.3] | −0.5% [−0.6, −0.4] | yes |
| `played` | −1.4% [−1.5, −1.3] | −1.2% [−1.3, −1.1] | −1.2% [−1.3, −1.1] | −1.0% [−1.1, −1.0] | **chosen** |

Intervals here are 95%; the rule used 99%, and both arms cleared it.

| Stat | RMSE before, later | RMSE now, later | CRPS change, choosing | CRPS change, later | 80% range width before | Now | Range holds (should be) |
| --- | ---: | ---: | --- | --- | ---: | ---: | --- |
| Points | 5.950 | 5.851 | −2.3% [−2.5, −2.1] | −2.0% [−2.2, −1.9] | 15.29 | 14.55 | 85.4% (85.7%) |
| Rebounds | 2.500 | 2.451 | −2.3% [−2.5, −2.1] | −2.1% [−2.3, −1.9] | 6.13 | 5.89 | 88.5% (88.3%) |
| Assists | 1.817 | 1.792 | −1.5% [−1.6, −1.3] | −1.5% [−1.6, −1.3] | 4.19 | 4.08 | 90.9% (91.0%) |
| Threes | 1.225 | 1.219 | −0.9% [−1.0, −0.8] | −0.7% [−0.8, −0.6] | 2.64 | 2.61 | 93.6% (93.6%) |
| Steals | 0.914 | 0.910 | −0.6% [−0.7, −0.5] | −0.6% [−0.7, −0.5] | 1.97 | 1.95 | 94.8% (94.6%) |
| Blocks | 0.731 | 0.729 | −0.5% [−0.6, −0.4] | −0.5% [−0.6, −0.4] | 1.37 | 1.36 | 95.2% (95.3%) |
| Turnovers | 1.154 | 1.146 | −1.1% [−1.2, −1.0] | −0.9% [−1.0, −0.8] | 2.64 | 2.60 | 93.6% (93.6%) |
| Personal fouls | 1.319 | 1.301 | −1.8% [−2.0, −1.6] | −1.5% [−1.7, −1.3] | 3.39 | 3.31 | 92.4% (92.5%) |

"Should be" is the chance the forecast itself gives that range. Widths and ranges are for later seasons.

## Why it works

Minutes error for players who appeared, later seasons:

| Minutes | RMSE | Bias |
| --- | ---: | ---: |
| v10's projection | 6.74 | −1.19 |
| `trees` | 6.40 | −1.07 |
| `played` | 6.08 | −0.01 |

v10's projection and `trees` allow for a player sitting out, so they run low for those who do play. `played` answers the question a stat line asks.

## Limits

- **These lines assume the player appears.** They must not be added up into team totals, and need a separate chance of playing for games or
  season totals.
- The [simulator](m12-sim-minutes.md) uses these lines with the `trees` minutes, since it handles absences itself (#839).
- Every season here had been used in earlier work, so a live, sealed test is still needed.
- No player prop prices were compared, so this says nothing about beating a market.
