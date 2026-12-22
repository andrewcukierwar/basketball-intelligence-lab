# Opponent, form and home court in the stat lines (#845)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.** Nothing live, sealed or enrolled changed.
[Protocol](m12-line-context-protocol.md), committed before scoring.

**Answer: yes, a small and steady gain.** Adding the opponent, recent form and home court improves all eight stats, by about 0.2% on average,
in every season. The `all` version becomes the offline choice for [stat lines](m12-line-minutes.md). Nearly all of the gain is the opponent.

## Results

Change against #837's lines, averaged over eight stats, on players who appeared; 95% intervals. Choosing seasons are 2018-19 to 2022-23
(121,433 player-games). Later seasons are 2023-24 to 2025-26 (77,940) and were only reported.

| Version | CRPS, choosing | CRPS, later | RMSE, choosing | RMSE, later |
| --- | --- | --- | --- | --- |
| `opponent` | −0.17% [−0.19, −0.15] | −0.17% [−0.19, −0.15] | −0.17% [−0.19, −0.15] | −0.16% [−0.19, −0.14] |
| `form` | −0.01% [−0.01, −0.01] | −0.01% [−0.02, −0.01] | −0.01% [−0.01, −0.01] | −0.01% [−0.02, −0.01] |
| `all` | −0.19% [−0.21, −0.17] | −0.19% [−0.21, −0.17] | −0.19% [−0.21, −0.17] | −0.18% [−0.20, −0.16] |

All three passed the rule, which used 99% intervals; `all` had the lowest CRPS. By season its CRPS change runs from −0.23% to −0.16%.

| Stat, `all` | RMSE before, later | RMSE now, later | CRPS change, choosing | CRPS change, later | 80% range holds (should be) |
| --- | ---: | ---: | --- | --- | --- |
| Points | 5.851 | 5.845 | −0.13% [−0.16, −0.10] | −0.10% [−0.12, −0.07] | 85.4% (85.6%) |
| Rebounds | 2.451 | 2.448 | −0.13% [−0.16, −0.10] | −0.12% [−0.15, −0.09] | 88.5% (88.3%) |
| Assists | 1.792 | 1.789 | −0.15% [−0.18, −0.12] | −0.18% [−0.22, −0.13] | 90.9% (91.0%) |
| Threes | 1.219 | 1.217 | −0.17% [−0.21, −0.14] | −0.18% [−0.22, −0.14] | 93.6% (93.6%) |
| Steals | 0.910 | 0.908 | −0.14% [−0.17, −0.11] | −0.24% [−0.29, −0.20] | 94.8% (94.7%) |
| Blocks | 0.729 | 0.727 | −0.29% [−0.35, −0.23] | −0.26% [−0.34, −0.19] | 95.2% (95.3%) |
| Turnovers | 1.146 | 1.142 | −0.34% [−0.40, −0.29] | −0.31% [−0.38, −0.25] | 93.6% (93.6%) |
| Personal fouls | 1.301 | 1.300 | −0.17% [−0.19, −0.14] | −0.13% [−0.16, −0.10] | 92.4% (92.5%) |

"Should be" is the chance the forecast itself gives that range. All are within 0.23 points of it.

- **Turnovers, blocks and steals gain most.** Those depend heavily on the other team.
- **Points gain least.** #791's expected team totals already carry the opponent's scoring defence.
- **Recent form adds almost nothing** beyond the DARKO+ v2 rate, which already follows recent games.

## Limits

- The gain is about a seventh of what #837's minutes brought.
- The memory of 20 games and the prior of five games were set once and not tuned.
- The opponent input counts only players who had a pregame projection, and treats every position alike. It does not know who will guard whom.
- The [simulator](m12-sim-minutes.md) still uses #837's lines.
- No player prop prices were compared, so this says nothing about beating a market. A sealed live test is still needed.
