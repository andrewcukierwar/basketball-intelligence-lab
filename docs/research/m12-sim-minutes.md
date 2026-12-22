# The simulator with learned minutes (#839)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing live, sealed or enrolled changed.
[Protocol](m12-sim-minutes-protocol.md), committed before the first run and amended before the second.

**Answer: yes, on the second attempt.** With #837's minutes and stat lines, the [simulator's](m12-anchored-sim.md) points + rebounds + assists
CRPS falls about 3%. The other combined stats improve too, and total and margin CRPS show no detectable change. This is the new offline version of the simulator. **Home and away correlation still fails.**

## Results

CRPS, lower is better, on the same players, games and random seeds. The deciding seasons are 2021-22 and 2022-23. The later ones are 2023-24
to 2025-26.

| Draws | Change, deciding | Before, later | Now, later | Change, later | 80% range holds before (should be) | Now |
| --- | --- | ---: | ---: | --- | --- | --- |
| Points + rebounds + assists | −0.149 [−0.166, −0.134] | 4.241 | 4.111 | −0.129 [−0.139, −0.120] | 80.0% (83.5%) | 80.8% (83.5%) |
| Points + rebounds | −0.123 [−0.138, −0.110] | 3.882 | 3.778 | −0.104 [−0.112, −0.096] | 81.2% (83.9%) | 82.0% (83.9%) |
| Points + assists | −0.100 [−0.114, −0.089] | 3.520 | 3.432 | −0.088 [−0.096, −0.080] | 82.3% (84.4%) | 83.3% (84.5%) |
| Rebounds + assists | −0.052 [−0.059, −0.045] | 1.830 | 1.782 | −0.048 [−0.052, −0.044] | 84.3% (86.4%) | 84.9% (86.4%) |
| Steals + blocks | −0.005 [−0.006, −0.004] | 0.606 | 0.601 | −0.005 [−0.005, −0.004] | 93.2% (93.9%) | 93.4% (93.9%) |
| Game total | −0.004 [−0.017, +0.008] | 10.300 | 10.298 | −0.002 [−0.016, +0.012] | 81.3% | 81.2% |
| Game margin | −0.004 [−0.016, +0.009] | 7.654 | 7.655 | +0.002 [−0.008, +0.012] | 80.4% | 80.1% |

- **Every #795 check that passed before still passes**, in both periods.
- Later home and away correlation: real 0.276, simulated 0.338 (it was 0.335). It needs to be within 0.05.
  [Refitting every season](m12-sim-refit.md) (#841) fixes this but was not adopted.
- Win log loss: 0.5809 before, 0.5817 now in later seasons; 0.6088 and 0.6083 in deciding seasons.
- Combined ranges are still too narrow, by about 2.7 points for points + rebounds + assists (it was 3.5).

## Single stats and minutes

RMSE on players who appeared:

| | Before, deciding | Now, deciding | Before, later | Now, later |
| --- | ---: | ---: | ---: | ---: |
| Points | 5.989 | 5.857 | 5.936 | 5.832 |
| Rebounds | 2.531 | 2.476 | 2.502 | 2.453 |
| Assists | 1.762 | 1.736 | 1.817 | 1.792 |
| Threes | 1.211 | 1.203 | 1.226 | 1.219 |
| Steals | 0.889 | 0.885 | 0.914 | 0.911 |
| Blocks | 0.710 | 0.708 | 0.732 | 0.729 |
| Turnovers | 1.157 | 1.146 | 1.155 | 1.146 |
| Personal fouls | 1.345 | 1.325 | 1.317 | 1.301 |
| Minutes, top five | 6.32 | 6.04 | 6.17 | 5.90 |
| Minutes, the rest | 7.58 | 7.12 | 7.21 | 6.81 |

Minutes are the pregame projections each version starts from. Top five means a team's five highest projections.

## The first attempt failed

It used #837's `played` minutes, which assume the player appears. The simulator already divides minutes by the chance of playing, so absences
were counted twice. Joint player draws still improved, but the link between teammates broke, and with it the later-season check on points.
The second attempt uses the `trees` minutes, which allow for absences and add up to about 240, with the same stat lines.
#837 keeps every projection at 1 minute or more, so 15% of team sums run slightly over (at most 243.6). Each draw still fills the game exactly.

Covariance of errors between teammates, later seasons. Real values differ because each version is measured against its own forecasts.

| Pair | Real, first | Simulated, first | Real, second | Simulated, second |
| --- | ---: | ---: | ---: | ---: |
| Minutes, two of the top five | +6.02 | +9.91 | +7.51 | +7.41 |
| Minutes, top five and the rest | −3.93 | +0.52 | −5.83 | −5.91 |
| Points, two of the top five | −1.74 | −3.88 | −1.72 | −2.20 |
| Points, top five and the rest | −2.21 | −1.28 | −2.21 | −2.02 |

## Limits

- **Later seasons had been seen once before the second attempt.** The change fixes a definition and was not tuned, and the deciding
  seasons support it on their own, but a sealed live test is still needed.
- #795's constants were fitted on the deciding seasons, for both versions.
- No player prop prices were compared.
