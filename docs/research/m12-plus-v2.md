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
- **Rerun:** after the Core6 review's fixes to other families, EPM was run again at `7ac4d28c` to save
  every arm's game signal. Its ratings and predictions are byte-identical to the run above.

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

**Decision: advance `full`.** It had the best development score. These are the rerun's
numbers, after the Core6 review's fixes (protocol section 11.12). The first run made the same choice,
with 13.0660 on development and 13.7933 on stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| DARKO replica | 13.0780 | 13.8968 | 0.5891 |
| v1 wrapper (superseded) | 13.0505 | 13.8163 | 0.5861 |
| `native_replica` (not selectable) | 13.0971 | 13.8637 | 0.5860 |
| `data_refresh` | 13.1031 | 13.8409 | 0.5849 |
| `ageing` | 13.1033 | not scored |  |
| `shocks` | 13.0894 | not scored |  |
| `oncourt` | 13.0763 | not scored |  |
| **`full`** | **13.0636** | **13.7923** | **0.5829** |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.014 [−0.058, +0.029] on development and
  −0.105 [−0.155, −0.054] on stress.
- **On stress, against the others:** v1 wrapper −0.024 [−0.078, +0.028];
  Ten +0.017 [−0.048, +0.081]; v10 +0.086 [+0.042, +0.132].
- **Player possessions, 2022-23 to 2025-26:** no clear change, +0.0011 [−0.0033, +0.0055].
  Clearly better groups: none. Clearly worse: none.
- **What helped:** shocks and the tuned on-court fit, together. Neither did much alone, and ageing alone
  did nothing. The development gain over the replica is not clear; the stress gain is.
- **Tuning:** a 365-day half-life and penalties of 6,000 on both sides, against the replica's 730 days and
  6,000/12,000.
- **Resemblance to xRAPM:** the game signal correlates 0.965 with v10's, against
  0.954 for the replica. Errors correlate 0.9939 with v10's and 0.9899 with Ten's.
- **Stability:** year-to-year rating correlation 0.869, against 0.872 for the replica.
- **Uncertainty:** mean posterior standard deviation of the on-court fit, 1.90 points per 100.
- **Runtime:** 1,830 seconds. The scored commit is `7ac4d28c`.

## OpenRAPM+ (#815)

**Decision: advance `window`.** It had the best development score. `adaptive` tied it because
its tuning chose no adaptive penalty, which makes the two arms identical.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| OpenRAPM replica | 13.2348 | 13.8904 | 0.5882 |
| v1 wrapper (superseded) | 13.1392 | 13.8326 | 0.5858 |
| `native_replica` (not selectable) | 13.1751 | 13.8557 | 0.5879 |
| `data_refresh` | 13.0978 | 13.8209 | 0.5860 |
| `responses` | 13.0969 | not scored |  |
| **`window`** | **12.9972** | **13.7703** | **0.5838** |
| `adaptive` | 12.9972 | not scored |  |
| `hierarchical` | 13.0077 | not scored |  |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.238 [−0.342, −0.134] on development and
  −0.120 [−0.213, −0.027] on stress.
- **On stress, against the others:** v1 wrapper −0.062 [−0.141, +0.014];
  Ten −0.005 [−0.068, +0.056]; v10 +0.064 [+0.013, +0.114].
- **Player possessions, 2022-23 to 2025-26:** better than the replica, −0.0124 [−0.0202, −0.0048].
  Clearly better groups: new lineups, rookies, young players, older players. Clearly worse: none.
- **What helped:** possessions from earlier seasons, by a wide margin. The new prior inputs gave most of the
  rest. Different luck shares and team effects did not help.
- **Tuning:** a 730-day half-life and penalties of 6,500 for offence and 3,000 for defence. The replica uses
  this season only and 13,037.
- **Resemblance to xRAPM:** the game signal correlates 0.969 with v10's, against
  0.899 for the replica. That is the largest move towards xRAPM of any Core6 family: both now pool
  several seasons of possessions around a prior. The separate offence and defence responses, career-RAPM
  prior and fitted prior scales remain its own. Errors correlate 0.9942 with v10's and 0.9906 with Ten's.
- **Stability:** year-to-year rating correlation 0.923, against 0.708 for the replica.
- **Uncertainty:** mean posterior standard deviation of the ridge, 2.02 points per 100.
- **Runtime:** 1,537 seconds. The scored commit is `ccfab00d`.

## EI+ (#816)

**Decision: advance `data_refresh`.** It had the best development score, so the published window and
penalties stay.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| EI replica | 13.1038 | 13.9237 | 0.5908 |
| v1 wrapper (superseded) | 13.0808 | 13.8672 | 0.5885 |
| `native_replica` (not selectable) | 13.0603 | 13.8506 | 0.5866 |
| **`data_refresh`** | **13.0348** | **13.8137** | **0.5848** |
| `forward` | 13.0486 | not scored |  |
| `window` | 13.0402 | not scored |  |
| `weekly` | 13.0398 | not scored |  |
| `full` | 13.0531 | not scored |  |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.069 [−0.112, −0.025] on development and
  −0.110 [−0.154, −0.065] on stress.
- **On stress, against the others:** v1 wrapper −0.053 [−0.099, −0.007];
  Ten +0.038 [−0.026, +0.101]; v10 +0.108 [+0.065, +0.153].
- **Player possessions, 2022-23 to 2025-26:** better than the replica, −0.0139 [−0.0183, −0.0094].
  Clearly better groups: new lineups, rookies, young players, older players, role changes. Clearly worse: none.
- **What helped:** the rebuilt estimator and the newer box and tracking inputs. Predicting next season's
  RAPM, longer tuned windows and weekly refits did not.
- **Tuning:** none in the selected arm: 730 days and 8,000 on both sides. The tuned arms chose a tapered
  1,460-day window but scored slightly worse on development.
- **Resemblance to xRAPM:** the game signal correlates 0.967 with v10's, against
  0.946 for the replica. Errors correlate 0.9947 with v10's and 0.9912 with Ten's.
- **Stability:** year-to-year rating correlation 0.872, against 0.846 for the replica.
- **Uncertainty:** mean posterior standard deviation of the ridge, 1.64 points per 100.
- **Runtime:** 1,116 seconds. The scored commit is `7ac4d28c`.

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

## LEBRON+ (#818)

**Decision: advance `full`.** It had the best development score. These are the rerun's
numbers, after the ensemble review's fixes (protocol section 11.13). The first run made the same
choice, with 13.0521 on development and 13.7430 on stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| LEBRON replica | 13.3253 | 13.9432 | 0.5917 |
| v1 wrapper (superseded) | 13.2356 | 13.8935 | 0.5890 |
| `native_replica` (not selectable) | 13.3074 | 13.8782 | 0.5881 |
| `data_refresh` | 13.1801 | 13.8072 | 0.5853 |
| `roles` | 13.1984 | not scored |  |
| `lineup` | 13.1330 | not scored |  |
| `pooled` | 13.0860 | not scored |  |
| **`full`** | **13.0587** | **13.7387** | **0.5824** |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.267 [−0.372, −0.166] on development and
  −0.204 [−0.291, −0.120] on stress.
- **On stress, against the others:** v1 wrapper −0.155 [−0.239, −0.073];
  Ten −0.037 [−0.101, +0.026]; v10 +0.033 [−0.013, +0.080].
- **Player possessions, 2022-23 to 2025-26:** better than the replica, −0.0173 [−0.0252, −0.0094].
  Clearly better groups: new lineups, rookies, young players, older players, players who changed team. Clearly worse: none.
- **What helped:** tuning the window and penalties together (`pooled`), newer inputs and nonlinear lineup
  terms. The `roles` arm, which refits the weights and adds tracking and a replacement level, was worse than
  `data_refresh` on its own. `full` includes it, but no arm isolates what it adds there.
- **Tuning:** a 365-day half-life and penalties of 1,000 for offence and 2,000 for defence, against this
  season only and 3,000/3,000. The offence penalty, and the 4,000-possession padding towards
  replacement level, are the edge of their grids, so better values may lie outside.
- **Tuning limit:** padding and replacement settings are chosen on finished seasons before the one
  served, but not by a strict replay of each. Archetypes are fitted on whole seasons, and earlier seasons
  are described with the served season's archetypes. No served rating sees its own or a later season.
- **Resemblance to xRAPM:** the game signal correlates 0.965 with v10's, against
  0.885 for the replica. Errors correlate 0.9933 with v10's and 0.9905 with Ten's.
- **Stability:** year-to-year rating correlation 0.861, against 0.763 for the replica.
- **Uncertainty:** mean posterior standard deviation of the RAPM, 3.23 points per 100.
- **Runtime:** 916 seconds. The scored commit is `eb1b6674`.

## BPM+ (#813)

**Decision: advance `memory`.** It had the best development score, **but it is worse than its
replica on stress.** Stress never chooses a model, so the choice stands and the ensemble gets this arm.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| BPM replica | 13.2830 | 13.8106 | 0.5844 |
| v1 wrapper (superseded) | 13.2491 | 13.7962 | 0.5840 |
| `native_replica` (not selectable) | 13.2902 | 13.8112 | 0.5846 |
| `data_refresh` | 13.2121 | 13.8592 | 0.5866 |
| **`memory`** | **13.2077** | **13.8749** | **0.5870** |
| `era` | 13.2232 | not scored |  |
| `physical` | 13.2126 | not scored |  |
| `full` | 13.2118 | not scored |  |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.075 [−0.142, −0.008] on development and
  +0.064 [+0.010, +0.118] on stress.
- **On stress, against the others:** v1 wrapper +0.079 [+0.021, +0.137];
  Ten +0.099 [+0.027, +0.172]; v10 +0.169 [+0.105, +0.236].
- **Player possessions, 2022-23 to 2025-26:** better than the replica, −0.0136 [−0.0177, −0.0094].
  Clearly better groups: new lineups, rookies, young players, older players, players who changed team. Clearly worse: none.
- **What helped:** on development, carrying a player's past further. That did not hold on stress, where the
  published formula (`native_replica`, 13.8112) did better than either advanced arm. Refitting the
  weights and adding physical terms did not help on development.
- **Tuning:** 600 minutes of a rating with a half-life of half a season and a floor of 900 minutes.
- **Resemblance to xRAPM:** the game signal correlates 0.940 with v10's, against
  0.917 for the replica. Errors correlate 0.9867 with v10's and 0.9878 with Ten's.
- **Stability:** year-to-year rating correlation 0.886, against 0.787 for the replica.
- **Uncertainty:** none. BPM is a formula on box scores and gives no posterior.
- **Runtime:** 120 seconds. The scored commit is `ccfab00d`.

## ARC+ (#813)

**Decision: advance `no_shot_luck`.** It had the best development score and beat its replica on
development and stress.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| ARC replica | 13.1202 | 13.8925 | 0.5890 |
| v1 wrapper (superseded) | 13.1059 | 13.8388 | 0.5870 |
| `native_replica` (not selectable) | 13.0962 | 13.8428 | 0.5863 |
| `data_refresh` | 13.0858 | 13.8333 | 0.5857 |
| `channels` | 13.0778 | not scored |  |
| **`no_shot_luck`** | **13.0712** | **13.8247** | **0.5850** |
| `calibrated` | 13.0737 | not scored |  |
| `full` | 13.0751 | not scored |  |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.049 [−0.082, −0.016] on development and
  −0.068 [−0.103, −0.031] on stress.
- **On stress, against the others:** v1 wrapper −0.014 [−0.059, +0.031];
  Ten +0.049 [−0.022, +0.120]; v10 +0.119 [+0.071, +0.169].
- **Player possessions, 2022-23 to 2025-26:** no clear change, +0.0026 [−0.0010, +0.0063].
  Clearly better groups: none. Clearly worse: none.
- **What helped:** small steps. Counting only blocks as defensive shot making did best, by 0.015 over the
  same model without it. Separate channel worths and retuned settings helped less, and the two
  changes did not add up.
- **Tuning:** none in the selected arm; it keeps the replica's settings.
- **Resemblance to xRAPM:** the game signal correlates 0.969 with v10's, against
  0.955 for the replica. Errors correlate 0.9942 with v10's and 0.9888 with Ten's.
- **Stability:** year-to-year rating correlation 0.917, against 0.915 for the replica.
- **Uncertainty:** approximate mean standard deviation, 2.11 points per 100, from penalties and exposure
  alone. It ignores overlap between players.
- **Runtime:** 1,242 seconds. The scored commit is `ccfab00d`.

## PIPM+ (#819)

**Decision: advance `recency`.** It had the best development score and beat its replica on
development and stress. These are the rerun's numbers, after the ensemble review's fix (protocol
section 11.13). No score moved by more than 0.0002 from the first run.

| Arm | Development | Stress | Stress log loss |
| --- | ---: | ---: | ---: |
| PIPM replica | 13.5583 | 14.0129 | 0.5938 |
| v1 wrapper (superseded) | 13.4680 | 13.9457 | 0.5912 |
| `native_replica` (not selectable) | 13.4687 | 13.9034 | 0.5882 |
| `data_refresh` | 13.1955 | 13.8124 | 0.5851 |
| `refit` | 13.2080 | not scored |  |
| **`recency`** | **13.1631** | **13.8165** | **0.5850** |
| `full` | 13.1771 | not scored |  |
| Ten, common head | | 13.7756 | 0.5839 |
| xRAPM v10 | | 13.7058 | 0.5808 |

- **Against the replica:** −0.395 [−0.706, −0.192] on development and
  −0.196 [−0.277, −0.119] on stress.
- **On stress, against the others:** v1 wrapper −0.129 [−0.205, −0.057];
  Ten +0.041 [−0.025, +0.109]; v10 +0.111 [+0.050, +0.170].
- **Player possessions, 2022-23 to 2025-26:** better than the replica, −0.0233 [−0.0302, −0.0169].
  Clearly better groups: new lineups, rookies, young players, older players, players who changed team. Clearly worse: none.
- **What helped:** the new-player line and a padded team target gave most of the gain. Pooling seasons
  gave the best development score, but on stress `data_refresh` without it did as well (13.8124).
  Learned weights did not help.
- **Tuning:** on/off numbers pooled with a half-life of one season, and twice the published minutes for
  regressing low-minute players.
- **Resemblance to xRAPM:** the game signal correlates 0.943 with v10's, against
  0.816 for the replica. Errors correlate 0.9889 with v10's and 0.9895 with Ten's.
- **Stability:** year-to-year rating correlation 0.874, against 0.762 for the replica.
- **Uncertainty:** none. PIPM is a formula and gives no posterior.
- **Runtime:** 245 seconds. The scored commit is `eb1b6674`.
