# BIL xRAPM-Pure: protocol (#859)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** model, **Experimental** result.
Written after the DEV work below and before any candidate built here was scored on 2023-24 to 2025-26 or against a closing line.

**Question.** Can v10 drop its six Core6 ratings and SportsDataverse's ratings (SDV), use only ratings BIL computes itself, and lose nothing?

**Answer on DEV: almost.** No honest internal design tried here matches v10's 12.9532. The best ones score about 12.976. The
Stress run measures how much of that gap is real.

## What is locked

| Arm | Ratings | Side features |
| --- | --- | --- |
| `xrapm4` | v10's four xRAPM arms, 1/4 each | xRAPM only |
| `xrapm4_kalman` | the same four at 2/3 in total, plus the possession Kalman at 1/3 | the same 2/3 and 1/3 blend |

Everything else is v10: projected minutes, weekly scale matching, the 24-column margin head, the shot-quality stage and the win
probability fit. One third is the share SDV had beside xRAPM in v10.

**The possession Kalman** (`src/bil/models/bil_xrapm_pure.py`):

- It tracks offense and defense for every player and team, plus score, clock and home effects, with one full covariance matrix. It
  updates once a week from regular-season and playoff possessions since 2005-06. All possessions count equally.
- Each player's rating is 0.936 times a box prior plus a tracked difference. The box prior has separate offense and defense. It is a
  ridge fit of possession results on 44 box features, refitted every week, on possessions since 2003-04 and box scores since 1996-97.
- The target is half actual points and half luck-adjusted points. xRAPM's third arm, which uses a shot-skill estimate, has no counterpart here.
- Uncertainty grows daily, over each summer, and when a player changes teams. New players start at their box prior.
  A player with no NBA possessions yet gets the 15th percentile, as in v10.
- These variances were chosen on 2008-09 to 2017-18 possessions only, and then rounded.

**Not in the candidate:** Core6, SDV ratings, EPM or any other published rating, and odds. The run refuses a data
folder that holds Core6 or SDV ratings.

**Its other inputs are v10's own:** projected minutes, injury reports, box scores, draft picks, ages, college and Synergy statistics, and BIL's #684
impact ratings. The #684 ratings are the head's rating for games before 2016-17, when xRAPM begins, and the unit each arm is rescaled to
every week from 2021-22 on. They carry no weight of their own after 2015-16.

## Choice between the two arms

Use `xrapm4_kalman` if it beats `xrapm4` by at least 0.005 RMSE on 2018-19 to 2022-23 and is no more than 0.005 worse on DEV. Otherwise use `xrapm4`.

The rule was written after seeing these numbers, so it records a choice. It is not a test. The independent support is by possession: on
2018-19 to 2022-23, with blend weights fitted in hindsight, adding the Kalman raises xRAPM's gain in log likelihood from 1,436 to 1,482. Adding SDV instead gives 1,457.

## Stress, once

**Guards.** The run stops unless all of these hold:

- the DEV record is the committed one, and the choice worked out again from its sealed forecasts is the same;
- all code under `src` is committed and is the version that sealed DEV;
- the longer data reproduces every sealed DEV forecast, and v10 reproduces its own sealed forecasts, to 1e-9.

DEV itself, v10 included, runs with every input cut after 2022-23.

**Periods.** Gold is 2023-24 and 2024-25. Silver is 2025-26. Also both together, and each season. Intervals resample weeks, 10,000 draws,
seed 535.

**Decision.** Only the chosen arm against v10, on Gold and Silver together:

| Reading | Rule |
| --- | --- |
| Beats v10 | upper 95% limit of the RMSE difference below 0, and win log loss at most 0.001 worse |
| Worth running beside v10 in 2026-27 | difference at most +0.03, upper limit at most +0.06, and win log loss at most 0.001 worse |

The second rule only asks whether a prospective comparison is worth having. The model needs no outside ratings, so a near tie has value. Neither rule
replaces v10, enrolls anything or changes a live job.

**Also reported, and unable to change the decision:**

- the arm not chosen, against v10 and against the chosen arm;
- v10 and both arms against the #723 controls `ten`, `ten_return` and `matched`, with the #723 hurdles unchanged;
- the shared scorecard for each arm and period: margin RMSE, MSE, MAE and bias, win log loss, Brier score and
  bias, and calibration slopes.

**Closing line (#671), run last from the sealed forecasts.** RMSE of v10 and both arms minus the closing spread's, for the same periods and
intervals, on regular-season games that have a closing spread. Games without one are counted and left out. The close can use
news after the forecasts' cutoff 30 minutes before tip.

## What was known beforehand

- **Pure xRAPM's Stress score is not new.** #780 already reported 13.707 for xRAPM with v10's side features, and 13.702 with Core6
  dropped. The Kalman has never been scored there.
- **#831 saw Stress** and reported that recent team form, a weaker team ridge and faster forgetting helped in those seasons. None of
  them was used here as a reason for any choice.
- **DEV favors v10.** v10 was chosen over ten rounds on these same two seasons.
- **DEV was used heavily here too.** Dozens of variants were scored on it, so small differences between them mean little.

## DEV work, including what failed

RMSE, lower is better. "Five seasons" is 2018-19 to 2022-23, 5,829 games; v10 is 13.0546 there. These are prototype scores. The sealed DEV file has
the final ones for the locked arms.

| Tried | DEV | Five seasons | Kept |
| --- | ---: | ---: | --- |
| xRAPM, four arms | 12.9757 | 13.0745 | yes |
| xRAPM, three arms (no box-only arm) | 12.9800 | 13.0763 | no |
| xRAPM and SDV, no Core6 (for reference) | 12.9549 | 13.0553 | not internal |
| xRAPM 2/3, Kalman 1/3 | 12.9765 | 13.0684 | yes |
| The same at half and half | 12.9842 | 13.0715 | no |
| Weighting possessions by game state | 12.9774 | 13.0696 | no |
| Updating the Kalman daily | 12.9757 | 13.0678 | no, same score |
| Correcting its prior with xRAPM's 82 features | 12.9747 | 13.0682 | no, same score |
| Kalman in place of #684 ratings before 2016 | 12.9784 | 13.0673 | no, same score |
| Weekly possession-level stacker with 43 box traits, half weight | 12.9775 | 13.0637 | no |

- **The stacker** is the best internal result on five seasons. It improves possession likelihood in every period tried. It gains 0.005 on
  games over the simple blend, loses 0.001 on DEV, and needs far more machinery. It is a lead for later work.
- **No gain at all:** no-prior and tightly shrunk no-prior branches, a 75-day fast branch, xRAPM without team terms, regular season
  only, box-only and frozen-season priors, averages of several filters, full luck adjustment, one common rating scale, retraining xRAPM's
  prior on next-week possessions, and the filter's own uncertainty in the win probability.

**A leak was found and fixed.** The first weekly prototype took its ratings after absorbing the week when that week's first game was not on a Monday.
That made it look level with v10, near 13.056 over five seasons. The daily version scored worse, which exposed it. All scores from
that version were thrown out. The production filter takes ratings before absorbing any of that week, refuses to run otherwise, and has
tests that change all data from the cutoff on. Independent review
before Stress also found that a player seen only on defense after a trade was not treated as moved. That is fixed too. The issue's early 12.961 for a rough Kalman was not reproduced; its code was not available to check.
