# BIL-Joint: protocol (#863)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Original** model, **Experimental** result.
Written after the DEV work below and before this model was scored on 2023-24 to 2025-26 or against a closing line.

**Question.** #859 and #862 blend two estimators that learn from the same possessions: xRAPM, and a Kalman filter with one target. Can one model
replace both?

**Answer on DEV: yes, at about the same accuracy.** The joint model scores 12.974 on DEV and 13.073 over five seasons. #862's daily blend scores 12.972 and 13.070, and v10 scores
12.953 and 13.055. It is simpler and explains possessions slightly better, but it does not forecast games better.

## The model

`src/bil/models/bil_joint.py`. It tracks offense and defense for every player and team, with one full covariance matrix, updated after every game day since 2005-06.

**Three readings of each possession, one skill.** xRAPM fits three targets separately and averages the ratings. Here one model sees all three at once:

| Target | What it is | Its noise variance |
| --- | --- | ---: |
| `actual` | points per 100 possessions | 13,500 |
| `luck` | luck-adjusted points | 7,900 |
| `shots` | half of each shot's result replaced by its expected value for that shooter and spot | 6,200 |

- **Skill.** A player has one scoring impact, and all three targets measure it. `luck` and `shots` miss some real skill, so each also carries a lasting gap of
  its own, with 0.3 times the variance of the shared part. The rating is the shared part, which is skill at actual points.
- **Noise.** The three readings describe the same play, so their noise is correlated, 0.71 to 0.92. The model knows this. That is what stops it counting a possession three times.
- **Exact.** The filter tracks every player and team at all three targets together. A test shows that it gives the same ratings and uncertainty as one direct
  solve, with and without shot data.
- **No shot data** (before 2014-15, in 2017-18, and in playoffs). The filter learns from `actual` and `luck` only. It does not fill in the third target. The box priors'
  fits still need a third column there. The running prior uses the average of the other two, as in v10's playoffs. v10's xSPM keeps v10's own rule, which is actual
  points in 2017-18.

**Anchored on box priors.** A rating is 0.85 times a box prior plus a tracked difference. Offense and defense have separate priors. The prior is the average of two:

- #859's running prior: 44 box features, refitted every game day on all earlier possessions;
- v10's xSPM: 82 features, fitted once before each season, with features as of each game day (from 2016-17). It includes #862's player-list correction.

A box score moves the prior and a possession moves the tracked difference. Possessions also train the prior's coefficients, as in #859 and v10.

**Changes over time.** Uncertainty grows daily, over the summer (more for defense), and when a player changes teams. New players start at their box prior. Possessions carry xRAPM's
leverage weights. Playoffs count fully. These variances are #859's, chosen on 2008-09 to 2017-18, except the starting ones: 0.35 for offense and 1.0 for defense.

**In v10's head.** The joint rating replaces the whole consensus: the net rating and the three side features `warm_net`, `warm_od_asym` and `od_prod_diff`. Everything else is
v10. Players the model does not hold get the 15th percentile, as in v10. A player is dropped at the start of a season if they have had no possessions in the last 450 days.

**Not used:** Core6, SDV, EPM or any other published rating, and odds. The run refuses a data folder that holds Core6 or SDV ratings.

## What is scored

| Arm | Rating | Role |
| --- | --- | --- |
| `joint` | the joint model alone | **the candidate, fixed here** |
| `xrapm_joint` | 2/3 daily xRAPM, 1/3 joint | reported only |

`xrapm_joint` scores better on DEV (12.965 and 13.068) but keeps the two-model split this issue sets out to remove. So it cannot be chosen here, whatever it scores.

## Stress, once

**Guards.** The run stops unless all of these hold:

- the DEV record is the committed one, and all code under `src` is committed and is the version that sealed it;
- v10 reproduces its own sealed forecasts to 1e-9, and the longer data reproduces every sealed DEV forecast to 1e-9;
- #859's and #862's forecasts come from #862's sealed run, checked against its committed record.

DEV itself runs with every input cut after 2022-23.

**Periods.** Gold is 2023-24 and 2024-25. Silver is 2025-26. Also both together, and each season. Intervals resample weeks, 10,000 draws,
seed 535.

**Decision.** `joint` on Gold and Silver together, against v10, `weekly` (#859's xRAPM-Pure) and `daily` (#862):

| Reading | Rule |
| --- | --- |
| Beats it | upper 95% limit of the RMSE difference below 0, and win log loss at most 0.001 worse |
| May replace it | difference at most +0.01, upper limit at most +0.03, and win log loss at most 0.001 worse |

**The main comparison is with `daily`,** the current self-contained challenger. If `joint` may replace it, the recommendation is one model in place of two. If not, `daily` stays.
Neither rule replaces v10, enrolls anything or changes a live job.

**Also reported, and unable to change the decision:** `xrapm_joint`; every arm against the #723 controls `ten`, `ten_return` and `matched`, with the #723 hurdles unchanged; and the
shared scorecard for each arm and period.

**Closing line (#671), run last from the sealed forecasts,** as in #859. This is a diagnostic only.

**Player ratings.** Both runs write every player's offense, defense, net and standard errors for each game day to a private file, for M13 (#797).
The standard errors describe ratings that average zero across the league, and are the filter's own times 1.4. In 2018-19 to 2022-23, later possessions put players
about 1.9 times further from their ratings, in variance, than the filter expected (1.2 to 2.6 across eight checks). For half the checks the later possessions were scored
on `luck`, so part of that excess is the gap between targets. Wider variances inside the filter made its ratings worse, so only the reported error is scaled. It affects no forecast.

## What was known beforehand

- **Stress scores of the parts.** `weekly` got 13.690, `daily` 13.677, xRAPM alone 13.712 and v10 13.706. The Kalman helped there, and daily updating leaned the
  same way. This model is a daily Kalman filter, so those results favor its design. The issue asked for both.
- **#831 saw Stress** and reported that recent form and faster forgetting helped. This model's forgetting rates are #859's.
- **DEV has been used heavily** by v10, #859, #862 and this work. Small differences on it mean little.

## DEV work, including what failed

RMSE, lower is better. DEV is 2021-22 and 2022-23. "Five seasons" is 2018-19 to 2022-23. "Possessions" is the gain in log likelihood on 2018-19 to 2022-23, higher is
better, after the best single rescaling. Daily xRAPM and Kalman results are in #862's protocol. Rows marked with a dagger used ratings refreshed weekly in a prototype, for speed. The
sealed DEV file has the final scores.

| Tried | DEV | Five seasons | Possessions |
| --- | ---: | ---: | ---: |
| xRAPM alone† | 12.976 | 13.075 | 1,436 |
| `actual` alone† | 12.997 | 13.096 | 1,433 |
| `luck` alone† | 13.020 | 13.096 | 1,462 |
| `shots` alone† | 13.001 | 13.086 | 1,443 |
| Three separate filters, averaged† | 12.987 | 13.078 | 1,470 |
| Joint, no gaps between targets† | 13.066 | 13.126 | 1,409 |
| Joint, equal gaps on all three† | 12.982 | 13.082 | 1,464 |
| Joint, gaps on `luck` and `shots` only† | 12.976 | 13.076 | 1,484 |
| The same with a simpler prior† | 12.983 | 13.075 | 1,485 |
| The same with leverage weights† | 12.981 | 13.074 | 1,484 |
| First full version, daily: stand-in third target where shots are missing | 12.975 | 13.074 | 1,485 |
| **The model above, daily: `joint`** | 12.974 | 13.073 | 1,485 |
| 2/3 daily xRAPM and 1/3 joint: `xrapm_joint` | 12.965 | 13.068 | |
| 2/3 weekly xRAPM and 1/3 joint | 12.965 | 13.065 | |

- **The joint model holds nearly all of xRAPM's information.** Adding xRAPM to it raises the possession gain only from 1,485 to 1,488. On games, a regression still gives
  xRAPM about 40% of the weight, with wide error bars. This was not explained. Both were measured on the first full version.
- **The first full version was wrong where shot data is missing.** It put the average of the other two targets in the third one's place and treated it as a
  measurement of `shots`. Independent review caught this before Stress. The filter now uses only what was observed. Scores barely moved.
- **Assuming one skill with no gaps failed badly.** It trusts `shots` too much, because that target is quiet but misses real skill.
- **The simpler prior** drops an extra correction with v10's 82 features. It scored the same.
- **Settings are flat.** About 25 one-at-a-time changes to the gaps, noise, starting variance, seasonal and daily growth, trades, team variance, prior weight and
  prior shrinkage moved five-season RMSE by at most 0.006 from the version they started from. None was a clear gain.
- **Where the numbers come from.** The noise values were measured on 2014-15 to 2022-23. The gaps, starting variances, prior weights and shrinkage were chosen on
  2018-19 to 2022-23, by possessions and games together. So DEV scores flatter this model a little.
