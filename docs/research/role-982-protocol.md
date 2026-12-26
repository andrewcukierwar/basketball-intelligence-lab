# Rebuilding player talent from roles and possessions (#982)

**Original** method, **Experimental** evaluation. December 26, 2026.
`retrospective_exposed`, `prospective_claim: false`. Written before the first fit.
This study leaves the live runner, published ratings and forward recorder alone.
[Issue](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/982)

## Question

Can a player-only estimator improve on JALEN v1's player ratings? Learn what
earlier box-score roles predict on offense and defense, then credit each player
for what lineups do beyond that expectation. Let less established players and
those with changing roles move faster. No external rating, market, team forecast
or incumbent rating may enter that fit. This is separate from the tests in
#949, #909 and #916.

## Design and boundaries

- Use the Dec 25 M15 recovery run, its box appearances from 1996, and its
  possession panels from 2003. Use the game date as the availability boundary.
  Prior dates are assumed available. The files are revised historical inputs,
  not proof of receipt at tip. A full ID list may allocate array positions only.
- On each date use strictly earlier box scores to form long and recent rates
  for scoring, creation, shooting, turnovers, rebounding and defense. Include
  playing time, changes in role, experience and interactions. Learn two ridge
  coefficient vectors from lineup sums on **completed earlier seasons only**,
  with a separate intercept per season and the panel's game-state controls.
- Begin the residual filter in 2010. Use the #859 daily Gaussian update with
  full player covariance, no team states contributing to ratings, and separate
  offensive and defensive innovations. Increase process variance with limited
  career exposure and recent changes in playing time. Train on half actual and
  half #681 luck-adjusted points per 100, using #863 leverage. Include available
  playoffs in training. Save each pregame snapshot **before** updating on that
  date. Positive defense prevents points.
- Compare the adaptive model to its prior alone and the same model with common
  process variances. Also measure what the added role features contribute.
  The ablations explain a result and cannot replace the candidate after scoring.
- Development uses seasons starting in 2018–24, scoring 2020–24. Record any
  tuning here and freeze the code and choices before scoring 2025–26 and
  2026–27 through Dec 23. Reproduce the development predictions in the longer
  run. These later seasons have already been studied for other models.

## Paired tests

1. **Primary, player information.** On regular-season possessions in the #974
   game sample, predict actual points per 100 with the pregame ratings of the
   ten players who took part. Weight each lineup segment by its share. Fit a
   common specification for each arm on earlier seasons only, using an intercept,
   the eight pre-possession controls and separate offense and defense sums.
   This is a conditional lineup test. Realized lineups never enter game forecasts.
   Also report the subset involving a player with under 2,500 previous box
   possessions, and a check with both rating slopes fixed at one.
2. **Pregame margins.** Project each arm and the raw v1 player ratings with
   identical #974 projected minutes, no team terms, and #975's five-feature
   weekly ridge learned separately on strictly earlier weeks. Use the same
   15th-percentile fallback per side and arm for missing players in both tests.
   Report the full production replay separately. It includes other signals.
   Use #974's confirmed finals and corrections, including game 0022600432.
3. Report RMSE and paired differences (candidate minus comparator) with
   10,000 paired Monday–Sunday week bootstrap draws, seed 535. Grades include
   the two later seasons separately and pooled. Give every possession equal
   weight in the primary test, every game equal weight for margins. Report
   coverage. No switch, retuning or production action on either later score.

A case for a new forward study requires lower pooled errors in **both** tests
against v1 players, a below-zero upper 95% limit for the primary difference,
and neither later season worse on the primary test. This is a research screen.
No replay can justify changing production or adding a job.

## Development record, December 26, before the two later scores

The design above was committed at `151887c2`. The following choices use the five
development score seasons only. These comparisons are optimistic. The paired
intervals will reflect sampling variation conditional on the chosen models.

- The first fit used 38 of #859's long rates and trends plus 16 features for
  workload, role changes and interactions. Review found that a snapshot request
  on a date with no panel advanced process noise. Fixed before grading in
  `64a59547`. With that fit and scorer `ce256aa8`, adaptive minus v1 was
  +0.00393 RMSE on 1,170,585 possessions and +0.02980 on 5,995 games.
- Two exploratory screens, 12 settings each including controls and repeats,
  changed priors while holding the first fit's residuals fixed. These were
  approximations, not complete filter runs. Tried tenure, appearance frequency,
  production over recent weeks, longer absences, extra trends and interactions,
  starting and closing shifts, less regularization and downweighting old seasons.
  Tenure and appearance frequency together cut the margin deficit to 0.0113.
  Adding recent production and gaps helped the possession test. The larger
  group including game situations and interactions gave up 0.006 in margin
  RMSE for a further 0.0012 in possession RMSE. Omit it.
- Refit the whole system at `b35695e0` using 89 features. The differences became
  −0.00935 on possessions and +0.00939 on margins. Compared with the fixed-rate
  ablation the changes were +0.00012 and +0.00001. The evidence so far favors
  the extra inputs. It gives little support to the personalized rates.
- On each full fit inspected 12 common residual multipliers and 10 combinations
  of separate component weights, including repeats. These were diagnostics on
  the saved components. In the expanded fit, regressing points on those parts
  and controls over development gave offensive prior and residual slopes of
  1.14 and 0.67, defensive slopes of 0.94 and 1.00. This suggested testing a
  stronger offensive prior, with less variance assigned to offensive residuals.
- The last development check reran the actual possession filter with three
  changes, reusing the frozen 89-feature coefficients. Starting from 118.43976
  possession RMSE and 13.41587 margin RMSE, changing only the prior weights gave
  118.44010 and 13.41162. Reducing only offensive residual variance gave
  118.43950 and 13.41652. Both together gave 118.43982 and 13.41078. Choose
  **both** for the lower margin and unit-slope errors, giving up 0.00006 in
  the primary test against the unmodified 89-feature fit.

### Fixed settings for the later run

- Use the complete fit, including ablations, at these settings. The activity
  features measure observed tenure since the first available box (left-truncated
  in 1996, capped at 20 years), gaps including offseasons, and recent production.
  Neither age nor injury status is observed. Exponential half-lives are 450,
  110 and 21 calendar days. The base 38 regressors have penalties of 15,000
  (offense) and 35,000 (defense), the other 51 four times those. Context has
  penalty 10 after projecting out each season's level.
- Multiply the box fit by 1.02 on offense and 0.85 on defense. Start the residual
  variance at 0.35 and 1.4 respectively. Add 0.0001 and 0.000176 per day,
  0.05 and 0.156 per offseason and 0.00335 and 0.020 on observing a transfer.
  Multiply the daily and offseason additions by
  `0.65 + 1.9 / (1 + career_possessions / 2500) + min(abs(change), 1.5)`.
  Here `change` is the shift in minutes per appearance from the long rate to
  the 21-day rate (four pseudo-appearances at the long rate), divided by eight.
  The fixed arm sets this multiplier to one. The basic arm keeps adaptive
  updating and uses just the 38 base columns. The prior-only arm drops the
  residual. Use #859's remaining settings, including the 450-day retirement
  check at season start. Exclude team effects throughout.
- Use season-expanding lineup regressions with a 0.000001 diagonal stabilizer.
  The pregame game head keeps #975's 0.001 penalty. Resample the two later
  seasons together for the pooled intervals. Require the same Git source tree
  at fit and score on both runs. Reproduce the seven development snapshot
  files and ten prediction files byte for byte before computing later grades.
