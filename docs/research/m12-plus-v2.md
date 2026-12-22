# Estimator-native Plus v2 results (#810–#819)

**Status:** #810 scored; the other families follow one at a time. The rules and grids are in
[section 11 of the protocol](m12-frontier-protocol.md#11-estimator-native-plus-v2-addendum-810819-2026-12-21).
Everything here is `retrospective_exposed`, with no prospective claim. The v1 and v10 stress
scores were known before these models were designed.

RMSE is points of game margin; lower is better. Development is 2021-22 and 2022-23 (2,460
games), and stress is 2023-24 to 2025-26 (3,680). Intervals are 95%, clustered by week.

## EPM+ (#810)

**Decision: advance `skills_tierf_od`** under the development-only rule. The margin over the plain
data refresh was 0.0005 on development, and the refresh did better on stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| EPM replica | 13.0728 | 13.8582 | 0.5885 |
| `native_replica` (not selectable) | 13.0566 | 13.7999 | 0.5852 |
| `data_refresh` | 13.0322 | 13.7568 | 0.5830 |
| `skills` | 13.0590 | not scored | |
| `skills_tierf` | 13.0362 | not scored | |
| `skills_od` | 13.0551 | not scored | |
| **`skills_tierf_od`** | **13.0317** | **13.8038** | **0.5850** |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

The v1 wrapper kept the replica for this family, so it has no separate row.

- **Against the replica:** −0.041 [−0.102, +0.021] on development and −0.054 [−0.103, −0.003] on
  stress. It does not beat Ten (+0.028 [−0.033, +0.090]) and trails v10
  (+0.098 [+0.060, +0.137]).
- **Player possessions, 2022-23 to 2025-26:** −0.0076 [−0.0125, −0.0026] points per 100 against
  the replica. Rookies −0.016 [−0.028, −0.004]; older players −0.017 [−0.025, −0.009]; players
  who changed teams +0.003 [−0.016, +0.023].
- **Where the gain came from:** the possession panel and the tracking and rookie block. Estimated
  Skills alone added nothing over raw rates (13.0590 against 13.0566).
- **Tuning:** both searches chose a 730-day half-life with penalties of 8,000 for offence and 4,000
  for defence. The best settings improved possession error by about 0.001% over the replica's.
- **Resemblance to xRAPM:** every arm's game signal is closer to xRAPM v10's than the replica's
  is: 0.955 for the replica, 0.970 for `native_replica`, 0.972 for the selected arm. The native
  rebuild accounts for most of the rise, and it shares the panel, not the model. The
  selected arm's errors correlate 0.9932 with the replica's, 0.9947 with v10's and 0.9906 with
  Ten's, so it brings little new diversity to an ensemble.
- **Stability:** year-to-year rating correlation 0.898, against 0.845 for the replica.
- **Uncertainty:** mean posterior standard deviation 1.84 points per 100, treating the prior as known.
- **Skill settings at a grid edge:** the longest decay for three-point percentage, the shortest
  for minutes, and the lightest padding for minutes, free-throw percentage and most counting rates.
- **Runtime:** 876 seconds. Ratings and predictions are private; the scored commit is `731480ec`.
