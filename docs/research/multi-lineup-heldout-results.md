# Multi-lineup RAPM held-out comparison

Retain the stable-lineup reference. The event-share fit improved mixed-possession MSE in the common 2021–22 and 2022–23 sample. The stable and playoff MSE intervals both extended above zero, so the [registered advancement rule](multi-lineup-action-exposure-protocol.md#reconciliation-first-then-fit) did not pass. The clock-fractional comparator had a slightly smaller mixed MSE than event shares. [Issue #164](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/164)

## Matched development results

The W2 study covered 511,776 possessions and 2,598 games across ten held-out blocks. The event-share and clock-fractional fits used the same admitted opportunities, with ridge scaling between 1.1445 and 1.1476. All arms predicted with the same event-share representation. Deltas compare the event-share fit to the stable fit unless the column names the clock fit. The intervals use 2,000 paired game-cluster bootstrap draws. Possession MSE uses squared points per 100 possessions. Team-game RMSE uses summed control points.

| Cohort | Possessions | Games | Event MSE minus stable [95% interval] | Event team-game RMSE minus stable [95% interval] | Event MSE minus clock [95% interval] |
| --- | ---: | ---: | --- | --- | --- |
| All | 511,776 | 2,598 | −18.47 [−20.58, −16.27] | −0.768 [−0.853, −0.678] | +0.014 [−0.062, +0.093] |
| Mixed | 64,709 | 2,598 | −159.53 [−165.52, −153.91] | −0.254 [−0.261, −0.247] | +0.233 [+0.0013, +0.467] |
| Stable | 447,067 | 2,598 | +1.95 [−0.25, +4.25] | +0.058 [−0.018, +0.138] | −0.017 [−0.099, +0.066] |
| Playoffs | 32,623 | 171 | −0.74 [−9.90, +7.83] | +0.015 [−0.327, +0.339] | −0.228 [−0.544, +0.090] |
| Scoreless | 252,443 | 2,598 | +680.73 [+676.60, +685.15] | +1.510 [+1.499, +1.522] | −0.711 [−1.194, −0.212] |

Clock-minus-stable mixed MSE was −159.76 [−165.78, −154.10]. The event-minus-clock mixed team-game RMSE difference was +0.000329 [+0.000034, +0.000628]. The unscaled event-share sensitivity changed mixed MSE by −159.91 [−165.93, −154.22] against stable. Its stable and playoff upper bounds were +4.14 and +7.65.

## Coverage and replay

Coverage reached 123,075 of 124,424 mixed archived opportunities (98.92%) across the four source seasons. The held-out seasons supported 64,709 of 65,391 mixed possessions (98.96%) and 511,776 of 512,473 total accepted possessions (99.86%). The lowest separately tabulated pooled clock-band coverage was 95.69% for 0–24 seconds remaining (2,575 / 2,691). Of mixed possessions with one offense lineup state, 23,669 of 24,007 were supported. For one defense lineup state, 21,388 of 21,564 were supported. The private aggregate receipt records joint game-state and lineup counts, all source strata and omission by player role. Among players with at least 200 opportunities in a role, median omission across the two seasons ranged from 0.10% to 0.14% by role. The 90th percentile ranged from 0.21% to 0.29%.

The forecast command reconstructed the [pinned #110 archives](rapm-lineup-exposure.md) without projecting control points into exposure tables, then joined only requested training keys before each cutoff. The score command verified the frozen prediction bytes before reconciling exact evaluation keys. This retrospective comparison conditions on the realized event path.

- Exact code `5d9bef725e4148130168bf7a9d2856a4fcadf07d`. Registration SHA-256 `cbf1df950be0d7e959e4c7dc9299e7da2930230bff5337a432ecba1d8c0255b7`.
- Private directory `data/processed/rapm_targets/issue-164-matched-heldout-5d9bef7`. Forecast receipt SHA-256 `6e9ce9891237c0def48232a1cb99956da9ca736135fc14f6367cb909e8a251c7`. Score SHA-256 `c68c86a19fc5d31aa6dfb91834e967fa4554a828baf051ac6b2668157ac7b1f3`. Outcome digest `a7af42018b76bb35b5354cc2d6ffebee02ab8462788924d8b702226cf12a3d90`.
- All 40 block-arm fits met the convergence gate. Forecast generation took 38.9 seconds at 2,578 MiB peak RSS. Scoring took 2.2 seconds at 1,180 MiB.
