# The simulator with learned minutes (#839)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing live, sealed or enrolled changed.
[Protocol](m12-sim-minutes-protocol.md), committed before the first run and amended before the second.

**Answer: yes, on the second attempt.** With #837's minutes and stat lines, the [simulator's](m12-anchored-sim.md) joint player draws improve
by about 3%, and game scores stay the same. This is the new offline version of the simulator. **Home and away correlation still fails.**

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
- Win log loss: 0.5809 before, 0.5817 now in later seasons; 0.6088 and 0.6083 in deciding seasons.
- Combined ranges are still too narrow, by about 2.7 points for points + rebounds + assists (it was 3.5).

## The first attempt failed

It used #837's `played` minutes, which assume the player appears. The simulator already divides minutes by the chance of playing, so absences
were counted twice. Joint player draws still improved, but the link between teammates broke, and with it the later-season check on points.
The second attempt uses the `trees` minutes, which allow for absences and add up to 240, with the same stat lines.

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
