# Estimator-native Plus v2 results (#810–#819)

**Status:** #810 and #811 scored; the other families follow one at a time. The rules and grids are in
[section 11 of the protocol](m12-frontier-protocol.md#11-estimator-native-plus-v2-addendum-810819-2026-12-21).
Everything here is `retrospective_exposed`, with no prospective claim. The v1 and v10 stress
scores were known before these models were designed.

RMSE is points of game margin; lower is better. Development is 2021-22 and 2022-23 (2,460
games), and stress is 2023-24 to 2025-26 (3,680). Intervals are 95%, clustered by week. They are
nominal: each family compares up to four method variants and a data refresh, and no interval is
adjusted for that search.

Player rows are possessions, not players. A possession counts as "rookie" with at least two rookies
on the floor, "older" with at least two older players, and "changed teams" with at least five.

## EPM+ (#810)

**Decision: advance `skills_tierf_od`** under the development-only rule. The margin over the plain
data refresh was 0.0004 on development, and the refresh did better on stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| EPM replica | 13.0728 | 13.8582 | 0.5885 |
| `native_replica` (not selectable) | 13.0566 | 13.7999 | 0.5852 |
| `data_refresh` | 13.0322 | 13.7569 | 0.5830 |
| `skills` | 13.0590 | not scored | |
| `skills_tierf` | 13.0362 | not scored | |
| `skills_od` | 13.0551 | not scored | |
| **`skills_tierf_od`** | **13.0318** | **13.8038** | **0.5850** |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

The v1 wrapper kept the replica for this family, so it has no separate row.

- **Against the replica:** −0.041 [−0.102, +0.021] on development and −0.054 [−0.103, −0.003] on
  stress. It does not beat Ten (+0.028 [−0.033, +0.090]) and trails v10
  (+0.098 [+0.060, +0.137]).
- **Player possessions, 2022-23 to 2025-26:** −0.0076 [−0.0125, −0.0026] points per 100 against
  the replica. Rookies −0.016 [−0.028, −0.004]; older players −0.017 [−0.025, −0.009]; players
  who changed teams +0.003 [−0.016, +0.023].
- **Where the gain came from:** the native rebuild as a whole, then the tracking and rookie block.
  No arm isolates the possession panel. Estimated Skills alone added nothing over raw rates (13.0590
  against 13.0566).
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
- **Runtime:** 990 seconds. Ratings and predictions are private.
- **This is a corrected second run.** Independent review of the first (`731480ec`) found that 2019-20
  season totals were readable during that season's bubble, and that tuning blocks covered every
  seventh game date instead of whole weeks. Both were fixed without changing the grid. The same arm
  was selected, and no score in the table moved by more than 0.0001.
- **Scored code:** `5ba9cab0`. The result file is stamped `de60e5d4` because later families were
  committed while it ran; its code was already loaded.

## xPM+ (#811)

**Decision: advance `targets`.** It had the best development score of the four variants. These are
the rerun's numbers, after the Core6 review's fixes (protocol section 11.12). The first run made the
same choice, with 13.0509 on development and 13.7243 on stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| xPM replica | 13.1000 | 13.8120 | 0.5859 |
| v1 wrapper (superseded) | 13.0396 | 13.7890 | 0.5845 |
| `native_replica` (not selectable) | 13.0877 | 13.8117 | 0.5857 |
| `data_refresh` | 13.0790 | 13.7376 | 0.5818 |
| `history` | 13.0810 | not scored | |
| `nonlinear` | 13.0790 | not scored | |
| **`targets`** | **13.0504** | **13.7216** | **0.5818** |
| `full_phase` | 13.0543 | not scored | |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.050 [−0.102, −0.003] on development and −0.091 [−0.132, −0.050] on
  stress.
- **Against the v1 wrapper:** worse on development (13.0504 against 13.0396), better on stress
  (−0.067 [−0.112, −0.023]). The wrapper is a comparison and could not be selected.
- **Against Ten and v10 on stress:** −0.054 [−0.111, −0.000] and +0.016 [−0.032, +0.063]. The first
  interval only just excludes zero; the second is not a clear difference.
- **Player possessions, 2022-23 to 2025-26:** no clear change against the replica, −0.0017
  [−0.0049, +0.0015]. New lineups improve, −0.0076 [−0.0119, −0.0033]; the rookie, older,
  changed-team and role-change groups do not clearly move.
- **What helped:** on stress, most of the gain is already in the data refresh. On development it
  came with tuning the possession fits. Longer history and squared terms added almost nothing.
- **Tuning:** 730 days, penalties of 1,000 for offence and 2,000 for defence, and two-point luck
  fully removed on both sides. The replica removed a quarter of it.
- **Resemblance to xRAPM:** the game signal correlates 0.967 with v10's, against 0.950 for the
  replica. Errors correlate 0.9933 with v10's and 0.9923 with Ten's.
- **Stability:** year-to-year rating correlation 0.854, against 0.846 for the replica.
- **Uncertainty:** the possession fit's mean posterior standard deviation, scaled by each season's
  stack weight, is 1.47 points per 100. It leaves out uncertainty in the prior and in the stack.
- **Runtime:** 839 seconds. The scored commit is `7ac4d28c`.

## DARKO+ (#812)

**Decision: advance `full`.** It had the best development score and beat its replica.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| DARKO replica | 13.0780 | 13.8968 | 0.5891 |
| v1 wrapper (superseded) | 13.0505 | 13.8163 | 0.5861 |
| `native_replica` (not selectable) | 13.1032 | 13.8623 | 0.5863 |
| `data_refresh` | 13.0950 | 13.8372 | 0.5848 |
| `ageing` | 13.0939 | not scored | |
| `shocks` | 13.0929 | not scored | |
| `oncourt` | 13.0685 | not scored | |
| **`full`** | **13.0660** | **13.7933** | **0.5831** |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.012 [−0.055, +0.031] on development, which is not a clear gain, and
  −0.103 [−0.152, −0.055] on stress, which is.
- **Against the v1 wrapper:** worse on development, and −0.023 [−0.074, +0.027] on stress.
- **Against Ten and v10 on stress:** +0.018 [−0.045, +0.080], and worse than v10 by 0.088
  [+0.044, +0.132].
- **Player possessions, 2022-23 to 2025-26:** no clear change against the replica overall, +0.0012
  [−0.0030, +0.0055], or in any player group.
- **What helped:** on development, tuning the on-court fit. Ageing and shocks each moved the score
  by about 0.001.
- **Tuning:** a 365-day half-life and penalties of 6,000 on both sides, against the replica's 730
  days and 6,000/12,000.
- **Resemblance to xRAPM:** the game signal correlates 0.964 with v10's, against 0.954 for the
  replica. Errors correlate 0.9939 with v10's and 0.9901 with Ten's.
- **Stability:** year-to-year rating correlation 0.872, the same as the replica.
- **Uncertainty:** mean posterior standard deviation of the on-court fit, 1.90 points per 100.
- **Runtime:** 1,757 seconds. The scored commit is `de60e5d4`.

## PULSE+ (#817)

**Decision: advance `data_refresh`.** It had the best development score and beat its replica on
development and stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| PULSE replica | 13.0932 | 13.8808 | 0.5874 |
| v1 wrapper (superseded) | 13.0619 | 13.8051 | 0.5846 |
| `native_replica` (not selectable) | 13.0372 | 13.8227 | 0.5846 |
| **`data_refresh`** | **13.0241** | **13.7833** | **0.5831** |
| `luck` | 13.0258 | not scored | |
| `events` | 13.0384 | not scored | |
| `full` | 13.0397 | not scored | |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.069 [−0.119, −0.019] on development and −0.097 [−0.138, −0.057] on
  stress.
- **Against the v1 wrapper:** better on development, and −0.022 [−0.067, +0.024] on stress, which is
  not a clear gain.
- **Against Ten and v10 on stress:** +0.008 [−0.055, +0.069], and worse than v10 by 0.078
  [+0.034, +0.122].
- **Player possessions, 2022-23 to 2025-26:** better than the replica, −0.0068 [−0.0101, −0.0037],
  and in new lineups, −0.0112 [−0.0157, −0.0065]. The other groups do not clearly move.
- **What helped:** the rebuilt filter and the newer inputs. Resetting ratings after trades improved
  the pre-2021 likelihood but not development, so it does not advance. Removing shooting luck
  gave almost the same development score.
- **Tuning:** the likelihood kept the replica's published variances. A yearly or monthly pull back
  towards the box prior never helped.
- **Resemblance to xRAPM:** the game signal correlates 0.961 with v10's, against 0.946 for the
  replica. Errors correlate 0.9947 with v10's and 0.9908 with Ten's.
- **Stability:** year-to-year rating correlation 0.914, against 0.911 for the replica.
- **Uncertainty:** mean posterior standard deviation of the total rating, 1.71 points per 100.
- **Runtime:** 893 seconds. The scored commit is `7ac4d28c`.
