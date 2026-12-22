# Totals with player scoring and learned minutes (#843)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing live, sealed or enrolled changed.
[Protocol](m12-totals-v2-protocol.md), committed before scoring. No closing total was read.

**Answer: no reliable improvement, so [#791's head](m12-totals-head.md) stays.** One version passed the rule set in advance, by a hair, and
its gain disappeared in later seasons. Adding player scoring looks more promising but did not pass.

## Results

Total points, overtime included. Choosing seasons are 2018-19 to 2022-23 (5,387 games). Later seasons are 2023-24 to 2025-26 (3,680
games). Changes are against `full`, #791's head. To qualify, the top of the 99% interval had to be below zero.

| Version | RMSE, choosing | Change (95%) | Top of 99% | RMSE, later | Change (95%) | MAE, later | CRPS, later |
| --- | ---: | --- | ---: | ---: | --- | ---: | ---: |
| `full` | 18.684 |  |  | 18.214 |  | 14.606 | 10.288 |
| `minutes` | 18.666 | −0.018 [−0.032, −0.005] | −0.0005 | 18.227 | +0.013 [−0.003, +0.029] | 14.611 | 10.293 |
| `scorers` | 18.635 | −0.049 [−0.104, +0.007] | +0.0241 | 18.161 | −0.053 [−0.098, −0.008] | 14.563 | 10.267 |
| `box` | 18.670 | −0.015 [−0.095, +0.072] | +0.1015 | 18.179 | −0.035 [−0.090, +0.018] | 14.580 | 10.279 |
| `fresh` | 18.683 | −0.001 [−0.096, +0.094] | +0.1211 | 18.199 | −0.015 [−0.086, +0.053] | 14.581 | 10.290 |
| `trees` | 18.860 | +0.176 [+0.055, +0.300] | +0.3361 | 18.468 | +0.254 [+0.125, +0.385] | 14.786 | 10.443 |

- **`minutes` (learned minutes) is what the rule selected.** It cleared the bar by 0.0005 points, one of five versions tried, and later seasons
  go the other way.
- **`scorers` (plus expected points from each player's scoring rate) gained about 0.05 in both periods.** It helped in all eight
  seasons, but the interval excludes zero only in later ones, which could not choose.
- More player stats (`box`) or a shorter memory (`fresh`) did not add to that. Boosted trees made totals clearly worse.

## Decision: a departure from the protocol

The protocol says a winner becomes the offline head. **`minutes` is not being adopted**, because a gain this small that reverses later is most
likely chance. This is the cautious direction and it was decided after seeing the later seasons. `scorers` is not adopted either, since it
did not pass. It joins the candidates for a sealed test in [m12-strength.md](m12-strength.md).

## Change by season, RMSE against `full`

| Season | `minutes` | `scorers` | `box` |
| --- | ---: | ---: | ---: |
| 2018-19 | −0.014 | −0.044 | +0.024 |
| 2019-20 | −0.045 | −0.030 | +0.105 |
| 2020-21 | −0.000 | −0.061 | −0.016 |
| 2021-22 | −0.021 | −0.105 | −0.105 |
| 2022-23 | −0.011 | −0.006 | −0.056 |
| 2023-24 | +0.029 | −0.036 | −0.004 |
| 2024-25 | +0.011 | −0.057 | −0.033 |
| 2025-26 | −0.001 | −0.066 | −0.068 |

## Limits

- **Undisclosed in the protocol:** the player-points input is the expected sum minus the league's current scoring level, like #791's rolling
  input, not the raw sum the protocol describes. It affects `scorers`, `box`, `fresh` and `trees`. The raw version was not tried.
- All versions share #791's filter rates, tuned on seasons up to 2020-21, so part of the choosing period is easier for every version alike.
- Totals are noisy. An error of about 18 points leaves little room to detect gains of 0.05.
- Closing totals are stored but were not compared. #791 leaves that to #784, which awaits a maintainer decision.
