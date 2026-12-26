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
